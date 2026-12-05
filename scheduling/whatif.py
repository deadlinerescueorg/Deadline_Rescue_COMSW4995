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

Every sentence comes from the ``scheduling.texts_whatif`` catalog; the
functions take a keyword ``lang`` (English by default, the original wording).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from .explain import duration_words, grouped_moves, merged_sessions
from .language import Lang
from .models import Session
from .replan import PlanDiff
from .solver import SolveStatus
from .texts_whatif import WHAT_IF
from .validation import TaskShortfall
from .wording import clock, day_label, join_and, short_weekday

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

# The English sentences, as tests and older callers read them.
NOT_SOLVED = WHAT_IF.text("en", "not_solved")
NO_PLAN_YET = WHAT_IF.text("en", "no_plan_yet")


def what_if_status(status: SolveStatus) -> WhatIfStatus:
    """Map a solver outcome to the student-facing what-if status."""
    if status in (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL):
        return "fits"
    if status == SolveStatus.TRIAGE:
        return "triage"
    if status == SolveStatus.INFEASIBLE:
        return "infeasible"
    return "unresolved"


def _t(lang: Lang, key: str, **fields: object) -> str:
    """Shorthand for a what-if template in ``lang``."""
    return WHAT_IF.text(lang, key, **fields)


def _and(parts: Sequence[str], lang: Lang) -> str:
    """Join ``parts`` as ``a``, ``a and b`` or ``a, b, and c`` (``a, b y c``)."""
    return join_and(lang, list(parts))


def _when(
    value: datetime, timezone: str, *, dated: bool = False, lang: Lang = "en"
) -> str:
    """Format an instant as the student's local ``Fri 3 PM`` or ``Fri 3:30 PM``.

    ``dated`` adds the date (``Fri, Nov 27, 3 PM``), for a move whose two ends
    would otherwise read alike on different weeks. Spanish reads ``vie 3 p. m.``
    and ``vie 27 nov, 3 p. m.``.
    """
    local = value.astimezone(ZoneInfo(timezone))
    time_text = clock(lang, local, minutes=False)
    if dated:
        return f"{day_label(lang, local)}, {time_text}"
    return f"{short_weekday(lang, local)} {time_text}"


def _count_key(stem: str, count: int) -> str:
    """Pick the singular or plural template of ``stem`` for ``count``."""
    return f"{stem}_one" if count == 1 else f"{stem}_many"


def _sessions(count: int, lang: Lang) -> str:
    """Count sessions: ``1 session``, ``2 sessions``."""
    return _t(lang, _count_key("sessions", count), count=count)


def _on_days(sessions: Sequence[Session], timezone: str, lang: Lang) -> str:
    """Name the local weekdays ``sessions`` fall on, first to last, once each."""
    days: list[str] = []
    for session in sessions:
        label = short_weekday(lang, session.start.astimezone(ZoneInfo(timezone)))
        if label not in days:
            days.append(label)
    return _and(days, lang)


def change_clauses(
    changes: PlanDiff,
    timezone: str,
    titles: Mapping[str, str],
    *,
    lang: Lang = "en",
) -> list[str]:
    """Describe a replan diff as short verb phrases, moves first.

    Back-to-back blocks count as one session, as the week grid shows them.
    Up to :data:`MAX_NAMED_MOVES` moves are named; the rest are counted.
    """
    clauses: list[str] = []
    moves = grouped_moves(changes.moved)
    for group in moves[:MAX_NAMED_MOVES]:
        title = titles.get(group[0].current.task_id, _t(lang, "a_study_session"))
        before = group[0].previous.start.astimezone(ZoneInfo(timezone))
        after = group[0].current.start.astimezone(ZoneInfo(timezone))
        # The same weekday on another date would read as no move at all.
        dated = before.weekday() == after.weekday() and before.date() != after.date()
        clauses.append(
            _t(
                lang,
                "move",
                title=title,
                before=_when(before, timezone, dated=dated, lang=lang),
                after=_when(after, timezone, dated=dated, lang=lang),
            )
        )
    if len(moves) > MAX_NAMED_MOVES:
        rest = len(moves) - MAX_NAMED_MOVES
        clauses.append(_t(lang, _count_key("move_more", rest), count=rest))
    added = merged_sessions(changes.added)
    if added:
        clauses.insert(
            0,
            _t(
                lang,
                _count_key("add", len(added)),
                count=len(added),
                days=_on_days(added, timezone, lang),
            ),
        )
    removed = merged_sessions(changes.removed)
    if removed:
        clauses.append(
            _t(
                lang,
                _count_key("drop", len(removed)),
                count=len(removed),
                days=_on_days(removed, timezone, lang),
            )
        )
    return clauses


def shortfall_clause(
    item: TaskShortfall, titles: Mapping[str, str], *, lang: Lang = "en"
) -> str:
    """Say what one task would lose: skipped entirely, or only partly planned."""
    title = titles.get(item.task_id, _t(lang, "an_assignment"))
    if not item.planned_minutes:
        return _t(lang, "skipped", title=title)
    return _t(
        lang,
        "partial",
        title=title,
        planned=duration_words(item.planned_minutes, lang=lang),
        remaining=duration_words(item.remaining_minutes, lang=lang),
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


def what_if_summary(facts: WhatIfFacts, *, lang: Lang = "en") -> str:
    """Write the calm summary shown above the Save and Never mind buttons."""
    if facts.status == "unresolved":
        return _t(lang, "not_solved")
    if facts.status == "infeasible":
        return _t(lang, "infeasible")
    if not facts.has_baseline:
        count = len(merged_sessions(facts.sessions))
        lead = _t(
            lang,
            "no_baseline",
            no_plan=_t(lang, "no_plan_yet"),
            sessions=_sessions(count, lang),
        )
    else:
        clauses = (
            change_clauses(facts.changes, facts.timezone, facts.titles, lang=lang)
            if facts.changes
            else []
        )
        lead = (
            _t(lang, "changes", clauses=_and(clauses, lang))
            if clauses
            else _t(lang, "no_change")
        )
    if facts.status == "fits":
        everything = _t(lang, "everything_here" if facts.excluded else "everything")
        ending = (
            _t(lang, "would_fit", everything=everything)
            if facts.baseline_was_short or not facts.has_baseline
            else _t(lang, "on_time", everything=everything)
        )
    else:
        given = _and(
            [
                shortfall_clause(item, facts.titles, lang=lang)
                for item in facts.shortfalls
            ],
            lang,
        )
        ending = _t(lang, "give", given=given)
    return " ".join([lead, ending, *_left_out(facts, lang)])


def _left_out(facts: WhatIfFacts, lang: Lang) -> list[str]:
    """Say which unfinished work is due before the window, so is not in the plan."""
    names = [
        facts.titles.get(task_id, _t(lang, "an_assignment"))
        for task_id in facts.excluded
    ]
    if not names:
        return []
    return [_t(lang, _count_key("left_out", len(names)), names=_and(names, lang))]
