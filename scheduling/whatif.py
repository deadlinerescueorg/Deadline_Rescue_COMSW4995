"""Plain-language copy for the "what if" preview.

The what-if endpoint (``scheduling.api``) solves a proposed change without
saving it. This module turns the outcome into the calm summary the student
reads before deciding, from the same facts the plan explanations use (the
replan diff, the triage shortfalls and the solved request). It is pure: no
storage, no clock and no solver.

A summary is one to three short sentences:

* what would change, as the diff: "This would add 2 sessions on Thu and move
  Lab 4 from Fri 3 PM to Sat 10 AM.";
* then how it ends: "Everything is still on time." when the work fits,
  "Something would have to give: Quiz would be skipped." when only a triage
  plan exists, or an honest "can't tell" when the solver gave no plan.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from .explain import duration_words, grouped_moves, merged_sessions
from .models import Session
from .replan import PlanDiff
from .solver import SolveStatus
from .validation import TaskShortfall

# How a proposed change would turn out:
# * ``fits``: every confirmed task fits (a complete plan);
# * ``triage``: it does not all fit, and this is the best plan (with its
#   shortfalls) the student would get by choosing to plan anyway;
# * ``infeasible``: the solver proved it cannot all fit, and there was no
#   time to work out the best plan anyway;
# * ``unresolved``: the solver could not tell in time, or failed.
WhatIfStatus = Literal["fits", "triage", "infeasible", "unresolved"]

# Moves named in the summary before the rest are counted.
MAX_NAMED_MOVES = 2
HALF_DAY = 12  # Hours on a 12-hour clock face.
PAIR = 2  # Two items are joined with "and" alone.

NOT_SOLVED = (
    "I couldn't work out in time how this would change your week, so I can't "
    "say. Nothing has been changed."
)
NO_PLAN_YET = "You don't have an approved plan to compare with yet."


def what_if_status(status: SolveStatus) -> WhatIfStatus:
    """Map a solver outcome to the student-facing what-if status."""
    if status in (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL):
        return "fits"
    if status == SolveStatus.TRIAGE:
        return "triage"
    if status == SolveStatus.INFEASIBLE:
        return "infeasible"
    return "unresolved"


def _and(parts: Sequence[str]) -> str:
    """Join ``parts`` as ``a``, ``a and b`` or ``a, b, and c``."""
    if len(parts) <= PAIR:
        return " and ".join(parts)
    return f"{', '.join(parts[:-1])}, and {parts[-1]}"


def _when(value: datetime, timezone: str, *, dated: bool = False) -> str:
    """Format an instant as the student's local ``Fri 3 PM`` or ``Fri 3:30 PM``.

    ``dated`` adds the date (``Fri, Nov 27, 3 PM``), for a move whose two ends
    would otherwise read alike on different weeks.
    """
    local = value.astimezone(ZoneInfo(timezone))
    clock = f"{local.hour % HALF_DAY or HALF_DAY}"
    if local.minute:
        clock += f":{local.minute:02d}"
    clock += " AM" if local.hour < HALF_DAY else " PM"
    if dated:
        return f"{local:%a}, {local:%b} {local.day}, {clock}"
    return f"{local:%a} {clock}"


def _sessions(count: int) -> str:
    """Count sessions: ``1 session``, ``2 sessions``."""
    return f"{count} session{'' if count == 1 else 's'}"


def _on_days(sessions: Sequence[Session], timezone: str) -> str:
    """Name the local weekdays ``sessions`` fall on, first to last, once each."""
    days: list[str] = []
    for session in sessions:
        label = f"{session.start.astimezone(ZoneInfo(timezone)):%a}"
        if label not in days:
            days.append(label)
    return _and(days)


def change_clauses(
    changes: PlanDiff, timezone: str, titles: Mapping[str, str]
) -> list[str]:
    """Describe a replan diff as short verb phrases, moves first.

    Back-to-back blocks count as one session, as the week grid shows them.
    Up to :data:`MAX_NAMED_MOVES` moves are named; the rest are counted.
    """
    clauses: list[str] = []
    moves = grouped_moves(changes.moved)
    for group in moves[:MAX_NAMED_MOVES]:
        title = titles.get(group[0].current.task_id, "a study session")
        before = group[0].previous.start.astimezone(ZoneInfo(timezone))
        after = group[0].current.start.astimezone(ZoneInfo(timezone))
        # The same weekday on another date would read as no move at all.
        dated = before.weekday() == after.weekday() and before.date() != after.date()
        clauses.append(
            f"move {title} from {_when(before, timezone, dated=dated)} "
            f"to {_when(after, timezone, dated=dated)}"
        )
    if len(moves) > MAX_NAMED_MOVES:
        rest = len(moves) - MAX_NAMED_MOVES
        clauses.append(f"move {rest} other session{'' if rest == 1 else 's'}")
    added = merged_sessions(changes.added)
    if added:
        clauses.insert(0, f"add {_sessions(len(added))} on {_on_days(added, timezone)}")
    removed = merged_sessions(changes.removed)
    if removed:
        clauses.append(
            f"drop {_sessions(len(removed))} on {_on_days(removed, timezone)}"
        )
    return clauses


def shortfall_clause(item: TaskShortfall, titles: Mapping[str, str]) -> str:
    """Say what one task would lose: skipped entirely, or only partly planned."""
    title = titles.get(item.task_id, "an assignment")
    if not item.planned_minutes:
        return f"{title} would be skipped"
    return (
        f"{title} would get {duration_words(item.planned_minutes)} of its "
        f"{duration_words(item.remaining_minutes)}"
    )


@dataclass(frozen=True)
class WhatIfFacts:
    """What the summary is written from.

    ``changes`` is the diff against the current approved plan (None when the
    solver produced no plan, or there is no approved plan). Without a baseline
    (``has_baseline`` false) there is nothing to diff, so the plan is described
    by its size instead. ``baseline_was_short`` says the approved plan already
    left work out, so "still on time" would be untrue. ``excluded`` holds the
    ids of unfinished assignments due before the planning window starts: they
    are not in the plan, so the summary names them.
    """

    status: WhatIfStatus
    changes: PlanDiff | None
    timezone: str
    titles: Mapping[str, str]
    shortfalls: Sequence[TaskShortfall] = ()
    sessions: Sequence[Session] = ()
    has_baseline: bool = True
    baseline_was_short: bool = False
    excluded: Sequence[str] = ()


def what_if_summary(facts: WhatIfFacts) -> str:
    """Write the calm summary shown above the Save and Never mind buttons."""
    if facts.status == "unresolved":
        return NOT_SOLVED
    if facts.status == "infeasible":
        return (
            "This would not all fit before your deadlines, and there wasn't "
            "time to work out the best plan. Nothing has been changed."
        )
    if not facts.has_baseline:
        count = len(merged_sessions(facts.sessions))
        lead = f"{NO_PLAN_YET} With this, your plan would have {_sessions(count)}."
    else:
        clauses = (
            change_clauses(facts.changes, facts.timezone, facts.titles)
            if facts.changes
            else []
        )
        lead = (
            f"This would {_and(clauses)}."
            if clauses
            else "This would not change your plan."
        )
    if facts.status == "fits":
        everything = "Everything in this plan" if facts.excluded else "Everything"
        ending = (
            f"{everything} would fit."
            if facts.baseline_was_short or not facts.has_baseline
            else f"{everything} is still on time."
        )
    else:
        given = _and(
            [shortfall_clause(item, facts.titles) for item in facts.shortfalls]
        )
        ending = f"Something would have to give: {given}."
    return " ".join([lead, ending, *_left_out(facts)])


def _left_out(facts: WhatIfFacts) -> list[str]:
    """Say which unfinished work is due before the window, so is not in the plan."""
    names = [facts.titles.get(task_id, "an assignment") for task_id in facts.excluded]
    if not names:
        return []
    verb = "is" if len(names) == 1 else "are"
    return [
        f"{_and(names)} {verb} due before your planning window starts, so "
        f"{'it is' if len(names) == 1 else 'they are'} not in this plan."
    ]
