"""Deterministic explanations of solver outcomes and replanning changes.

Neither the model nor the UI is trusted to explain why a plan is infeasible or
why a block moved. These functions derive those explanations from the request
itself, so the student sees reasons the solver's inputs actually support. The
scheduling API returns them as ``SchedulePreview.explanation`` and the agent
reuses them through ``agent.explain``.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from functools import lru_cache
from zoneinfo import ZoneInfo

from .checkins import session_blocks
from .models import (
    BLOCK,
    BLOCK_MINUTES,
    MINUTE,
    Importance,
    MealWindow,
    RestRule,
    RestRules,
    ScheduleRequest,
    Session,
    Task,
)
from .replan import MovedSession, PlanDiff
from .solver import SolveResult, SolveStatus, is_night, solve_schedule
from .spacing import MIN_REVIEW_DAYS, exam_spacing
from .validation import TaskShortfall, head_start_progress

# Wall-clock cap on the solve that confirms rest allowed once would fit work
# with prerequisite links before the plan offers it (see _fits_with_rest).
REST_CHECK_SECONDS = 2.0

STATUS_TEXT: dict[SolveStatus, str] = {
    SolveStatus.FEASIBLE: "A complete schedule passed independent validation.",
    SolveStatus.OPTIMAL: (
        "A complete schedule passed independent validation and keeps as many "
        "earlier study blocks as possible."
    ),
    SolveStatus.TRIAGE: (
        "This plan leaves some confirmed work unplanned. It passed independent "
        "validation and plans as much as the solver found room for, most "
        "important first; the work it leaves out is listed."
    ),
    SolveStatus.INFEASIBLE: "The solver proved that the confirmed work cannot fit.",
    SolveStatus.UNRESOLVED: (
        "The solver ran out of time before finding a schedule. This does not "
        "prove that the work cannot fit; nothing was changed."
    ),
    SolveStatus.SOLVER_ERROR: "The solver failed unexpectedly; nothing was changed.",
    SolveStatus.INVALID_PLAN: (
        "The solver's schedule failed independent validation, so it was "
        "discarded and nothing was changed."
    ),
}


@dataclass(frozen=True)
class Shortfall:
    """Work due by ``due`` that exceeds the study time available before it."""

    due: datetime
    required_minutes: int
    available_minutes: int
    task_ids: tuple[str, ...]


HALF_DAY = 12  # Hours on a 12-hour clock face.


def local_label(value: datetime, timezone: str) -> str:
    """Format an instant as a local label such as ``Wed, Nov 25, 9:30 AM``."""
    local = value.astimezone(ZoneInfo(timezone))
    return f"{local_day(local)}, {_clock(local)}"


def local_day(value: datetime) -> str:
    """Format a local date as ``Wed, Nov 25`` (no zero padding, as the UI shows)."""
    return f"{value:%a}, {value:%b} {value.day}"


def _clock(value: datetime, *, meridiem: bool = True) -> str:
    """Format a local time as ``9:30 AM`` (``9:30`` when ``meridiem`` is off)."""
    text = f"{value.hour % HALF_DAY or HALF_DAY}:{value.minute:02d}"
    return f"{text} {'AM' if _is_am(value) else 'PM'}" if meridiem else text


def _is_am(value: datetime) -> bool:
    """Whether a local time falls before noon."""
    return value.hour < HALF_DAY


def _max_blocks(
    starts: Sequence[datetime],
    days: Sequence[tuple[datetime, datetime]],
    limits: Mapping[datetime, int],
) -> int:
    """Most free blocks that fit the daily limits, charged by local-day overlap.

    Validation charges each block the seconds it overlaps every local day, so a
    block that straddles local midnight (after a UTC-offset change) spends part
    of two days' limits. Blocks within one day are interchangeable, so only
    whether each boundary-crossing block is taken matters; a dynamic program
    over days settles that exactly. Blocks outside every bounded day and days
    without a limit are uncapped.
    """
    inside = [0] * len(days)
    # Per day: (seconds on that day, seconds on the next day) of its crossing block.
    crossing: dict[int, tuple[int, int]] = {}
    uncapped = 0
    for start in starts:
        end = start + BLOCK
        index = next(
            (i for i, (begin, stop) in enumerate(days) if begin <= start < stop), None
        )
        if index is None:
            uncapped += 1
        elif end <= days[index][1]:
            inside[index] += 1
        else:
            first = int((days[index][1] - start).total_seconds())
            crossing[index] = (first, int(BLOCK.total_seconds()) - first)
    block_seconds = int(BLOCK.total_seconds())
    # best[carried]: most blocks so far when ``carried`` seconds of the previous
    # day's crossing block land on this day (None means it was not taken).
    best: dict[int, int] = {0: 0}
    for index, (begin, _) in enumerate(days):
        limit = limits.get(begin)
        following: dict[int, int] = {}
        for carried, total in best.items():
            for take in (False, True) if index in crossing else (False,):
                spent = carried + (crossing[index][0] if take else 0)
                if limit is None:
                    room = inside[index]
                elif spent > limit:
                    continue
                else:
                    room = min(inside[index], (limit - spent) // block_seconds)
                nxt = crossing[index][1] if take else 0
                following[nxt] = max(following.get(nxt, -1), total + room + take)
        best = following
    return uncapped + max(best.values(), default=0)


def capacity_shortfalls(request: ScheduleRequest) -> list[Shortfall]:
    """Find deadlines whose cumulative work exceeds the free time before them.

    Each check is a capacity certificate: no schedule can place more work
    before a deadline than there are free blocks, after daily limits, ending by
    that deadline. An empty result means the conflict comes from combined
    constraints such as prerequisites rather than raw capacity.
    """
    free = request.free_block_starts()
    limits = {day_start: limit for _, day_start, _, limit in request.daily_capacity()}
    days = [(begin, end) for _, begin, end in request.local_days()]
    # Head starts (work due after the window) are never required, so they
    # cannot make a plan infeasible.
    paced = request.head_start_targets()
    pending = sorted(
        (
            task
            for task in request.tasks
            if task.required_blocks and task.id not in paced
        ),
        key=lambda task: task.due,
    )
    shortfalls: list[Shortfall] = []
    for due in sorted({task.due for task in pending}):
        due_tasks = [task for task in pending if task.due <= due]
        required = sum(task.required_blocks for task in due_tasks)
        available = _max_blocks(
            [start for start in free if start + BLOCK <= due], days, limits
        )
        if required > available:
            shortfalls.append(
                Shortfall(
                    due,
                    required * BLOCK_MINUTES,
                    available * BLOCK_MINUTES,
                    tuple(task.id for task in due_tasks),
                )
            )
    return shortfalls


def _rest_kept(request: ScheduleRequest) -> bool:
    """Report whether rest rules are set and hard for this request."""
    return not request.rest.is_empty and not request.rest_allowed_once


def _opened(request: ScheduleRequest) -> list[Shortfall] | None:
    """Capacity shortfalls if rest time were allowed once, or None.

    None when no rest rule is kept (nothing to open). Counted like
    ``capacity_shortfalls``, daily limits included.
    """
    if not _rest_kept(request):
        return None
    return capacity_shortfalls(replace(request, rest_allowed_once=True))


def _rest_gain(item: Shortfall, opened: Sequence[Shortfall] | None) -> int:
    """Minutes more a short deadline would have with rest allowed once."""
    if opened is None:
        return 0
    available = next(
        (other.available_minutes for other in opened if other.due == item.due),
        # No longer short at that deadline: everything it needs is free.
        item.required_minutes,
    )
    return max(0, available - item.available_minutes)


@lru_cache(maxsize=8)
def _fits_with_rest(request: ScheduleRequest) -> bool:
    """Report whether the request would have a complete plan with rest allowed.

    Without prerequisite links among required work the capacity count is
    exact: each task may use any free block before its deadline, so the
    work fits exactly when no deadline is over capacity, daily limits
    included. With links it is only necessary (a dependent may have to wait
    past its own deadline), so a short solve must find a plan; a solve that
    runs out of time counts as no. Cached, since the offer and the message
    ask about the same request.
    """
    opened = replace(request, rest_allowed_once=True)
    if capacity_shortfalls(opened):
        return False
    paced = request.head_start_targets()
    if not any(
        task.prerequisite_ids
        for task in request.tasks
        if task.required_blocks and task.id not in paced
    ):
        return True
    check = solve_schedule(opened, time_limit_seconds=REST_CHECK_SECONDS)
    return check.status in (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL)


def rest_conflict(request: ScheduleRequest, result: SolveResult) -> bool:
    """Report whether allowing rest time once would help an unfit plan.

    Only certificates count, so the offer is never empty: an infeasible
    request qualifies when its rest rules make some deadline over capacity
    and it would have a complete plan with rest allowed once
    (``_fits_with_rest``); a triage plan qualifies when rest allowed once
    adds free time before a deadline that is over capacity. Without a
    capacity certificate it is False, because rest time might not help.
    """
    if result.status not in (SolveStatus.INFEASIBLE, SolveStatus.TRIAGE):
        return False
    opened = _opened(request)
    shortfalls = capacity_shortfalls(request) if opened is not None else []
    if not shortfalls or opened is None:
        return False
    if result.status is SolveStatus.INFEASIBLE:
        return _fits_with_rest(request)
    return any(_rest_gain(item, opened) for item in shortfalls)


def _combined_rules(request: ScheduleRequest) -> str:
    """Name the rules that combine to limit a plan, rest time when it binds."""
    if _rest_kept(request) and request.rest_block_starts():
        return "ordering, daily limits, rest time and busy times"
    return "ordering, daily limits and busy times"


def explain_infeasible(request: ScheduleRequest, titles: Mapping[str, str]) -> str:
    """Explain a proven infeasible request in terms of capacity, when possible.

    When rest rules are what keeps the time short (the work would have a
    complete plan with rest allowed once), the message says so, names the
    rules, says how much rest time the first short deadline needs, and
    offers "just this once" or the Rest settings. When rest is only part of
    the shortage it says how much time the rules keep free, and promises
    nothing.
    """
    shortfalls = capacity_shortfalls(request)
    if not shortfalls:
        return (
            "Every deadline has enough free time on its own, but the tasks cannot "
            f"all fit together once {_combined_rules(request)} are combined. "
            "Freeing time or moving a deadline would help."
        )
    first = shortfalls[0]
    names = ", ".join(
        titles.get(task_id, "an assignment") for task_id in first.task_ids
    )
    missing = first.required_minutes - first.available_minutes
    lead = (
        f"Work due by {local_label(first.due, request.timezone)} ({names}) needs "
        f"{duration_words(first.required_minutes)}, but only "
        f"{duration_words(first.available_minutes)} of study time"
    )
    opened = _opened(request)
    if opened is not None and _fits_with_rest(request):
        return (
            f"{lead} is free before then once your rest is kept "
            f"({rest_summary(request.rest)}). Using about "
            f"{duration_words(missing)} of rest time before then would cover it. "
            "You can let this plan use rest time just this once, or change your "
            "rest rules in Settings."
        )
    text = (
        f"{lead} remain before then. About {duration_words(missing)} more would "
        "need to be freed, or a deadline, estimate or daily limit changed."
    )
    if gain := _rest_gain(first, opened):
        text += (
            f" Your rest rules ({rest_summary(request.rest)}) also keep "
            f"{duration_words(gain)} free before then."
        )
    return text


def duration_words(minutes: int) -> str:
    """Format minutes in words: ``17 hours``, ``2 hours 30 minutes``, ``45 minutes``."""
    hours, rest = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if rest or not hours:
        parts.append(f"{rest} minute{'s' if rest != 1 else ''}")
    return " ".join(parts)


def duration(minutes: int) -> str:
    """Format minutes tersely (``45 min``, ``1 h 30 min``) for email-draft facts.

    The extension-email validator matches these exact forms; student-facing
    explanations use ``duration_words`` instead.
    """
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{rest} min"
    return f"{hours} h" if not rest else f"{hours} h {rest} min"


def _series(parts: Sequence[str]) -> str:
    """Join independent clauses as ``a``, ``a, and b`` or ``a, b, and c``."""
    *rest, last = parts
    return ", ".join(rest) + ", and " + last if rest else last


_RANK = {Importance.LOW: 0, Importance.NORMAL: 1, Importance.HIGH: 2}


def _triage_lead(request: ScheduleRequest, shortfalls: Sequence[TaskShortfall]) -> str:
    """Say what still fits: all work above the most important cut task.

    The lead only claims a fit for priorities that some task with work
    actually has and that no shortfall touches.
    """
    worst = max(_RANK[item.importance] for item in shortfalls)
    paced = request.head_start_targets()
    present = {
        _RANK[task.importance]
        for task in request.tasks
        if task.required_blocks and task.id not in paced
    }
    if worst == _RANK[Importance.LOW] and present - {worst}:
        return "Everything important fits."
    if worst == _RANK[Importance.NORMAL] and _RANK[Importance.HIGH] in present:
        return "Everything marked high priority fits."
    return "Not everything is in this plan, so the most important work comes first."


def explain_triage(
    request: ScheduleRequest,
    shortfalls: Sequence[TaskShortfall],
    titles: Mapping[str, str],
) -> str:
    """Summarize a triage plan: what fits, what is cut short, and why.

    ``shortfalls`` comes from the validated plan (``SolveResult.shortfalls``),
    in task order. The reason is the first deadline whose work exceeds the
    free study time before it, as in :func:`explain_infeasible`, or the
    combination of rules when no single deadline is over capacity.
    """
    if not shortfalls:
        return "Everything fits."
    parts = [
        f"{titles.get(item.task_id, 'an assignment')} is skipped"
        if not item.planned_minutes
        else (
            f"{titles.get(item.task_id, 'an assignment')} gets "
            f"{duration_words(item.planned_minutes)} of its "
            f"{duration_words(item.remaining_minutes)}"
        )
        for item in shortfalls
    ]
    details = _series(parts)
    capacity = capacity_shortfalls(request)
    helped = False
    if capacity:
        first = capacity[0]
        opened = _opened(request)
        # The same test as ``rest_conflict``, so the offer and the button agree.
        helped = any(_rest_gain(item, opened) for item in capacity)
        kept = (
            f" once your rest is kept ({rest_summary(request.rest)})"
            if _rest_gain(first, opened)
            else ""
        )
        reason = (
            f"the work due by {local_label(first.due, request.timezone)} needs "
            f"{duration_words(first.required_minutes)}, but only "
            f"{duration_words(first.available_minutes)} of study time is free before "
            f"then{kept}."
        )
    else:
        # No capacity certificate: name the binding rules without claiming
        # that no better plan exists (a timed-out search may return a hint),
        # or that rest time would help.
        rules = (
            "busy times, rest time"
            if _rest_kept(request) and request.rest_block_starts()
            else "busy times"
        )
        reason = (
            "no single deadline is over capacity, but the deadlines, daily "
            f"limit, {rules} and task order together limit this plan."
        )
    closing = (
        "You can change an assignment's priority and make the plan again, or "
        "let this plan use some rest time just this once."
        if helped
        else "You can change an assignment's priority and make the plan again."
    )
    return (
        f"{_triage_lead(request, shortfalls)} {details[0].upper()}{details[1:]}. "
        f"Here's why: {reason} {closing}"
    )


def explain_head_starts(
    request: ScheduleRequest,
    sessions: Sequence[Session],
    titles: Mapping[str, str],
) -> list[str]:
    """Explain each head start on work due after the window, in task order.

    A full head start is the task's fair share of the time until it is due
    (``ScheduleRequest.head_start_targets``). A short or missing one ran out
    of free daytime: the solver plans head starts after work due sooner, in
    daytime only and never past six hours on a day (see
    ``scheduling.solver``), within busy time, study hours and daily limits.
    Targets of zero (the window is already over) are not mentioned.
    """
    lines: list[str] = []
    for item in head_start_progress(request, sessions):
        if not item.target_minutes:
            continue
        name = titles.get(item.task_id, "an assignment")
        due = local_day(item.due.astimezone(ZoneInfo(request.timezone)))
        # The free daytime can run out for many reasons (busy time, study
        # hours, the daily limit, work due sooner, the six-hour day), so the
        # reason names the rules head starts follow, not one binding limit.
        rule = (
            "since head starts come after work due sooner and keep days to six hours."
        )
        if not item.planned_minutes:
            lines.append(
                f"No head start on {name}, due {due}, yet: no free daytime is "
                f"left, {rule}"
            )
            continue
        lead = (
            f"A head start on {name}, due {due}: "
            f"{duration_words(item.planned_minutes)} of its "
            f"{duration_words(item.remaining_minutes)} in these two weeks"
        )
        if item.missing_blocks:
            lines.append(
                f"{lead}. A fair share is {duration_words(item.target_minutes)}, but "
                f"the rest doesn't fit in the free daytime left, {rule}"
            )
        else:
            lines.append(f"{lead}, its fair share of the time until then.")
    return lines


# A week: day labels within one week can be bare weekday names.
_WEEK = 7


def _day_list(days: Sequence[date]) -> str:
    """Name review days as ``Tue, Thu and Sat``, with dates past one week."""
    span = (days[-1] - days[0]).days if days else 0
    labels = [
        f"{day:%a}" if span < _WEEK else f"{day:%a} {day:%b} {day.day}" for day in days
    ]
    return _and(labels)


def _free_days(request: ScheduleRequest, task: Task) -> int:
    """Count local days with a free daytime block before the task is due."""
    zone = ZoneInfo(request.timezone)
    return len(
        {
            start.astimezone(zone).date()
            for start in request.free_block_starts()
            if start + BLOCK <= task.due and not is_night(start, request.timezone)
        }
    )


def explain_spacing(
    request: ScheduleRequest,
    sessions: Sequence[Session],
    titles: Mapping[str, str],
) -> list[str]:
    """Say how each exam's review is spread over the days before it.

    Spread review (see ``scheduling.spacing.exam_spacing``) names its days.
    Review that could not be spread says why, calmly: too few free days
    before the exam, or other work and limits filling the rest. Exams with
    nothing planned, and head-start exams that could not be spread (the head
    start's own line covers them), get no line.
    """
    tasks = {task.id: task for task in request.tasks}
    paced = request.head_start_targets()
    lines: list[str] = []
    for report in exam_spacing(request, sessions):
        if not report.days:
            continue
        name = titles.get(report.task_id, "the exam")
        days = _day_list(report.days)
        if report.spread:
            lines.append(
                f"{name} review is spread over {days}, a little each day, "
                "which helps it stick."
            )
            continue
        if report.task_id in paced:
            continue
        free = _free_days(request, tasks[report.task_id])
        # Only when the plan uses exactly the free daytime days; review in
        # night-only time, say, is named by its days instead.
        if 0 < free < MIN_REVIEW_DAYS and free == len(report.days):
            lines.append(
                f"Only one day was free before {name}, so its review is on that day."
                if free == 1
                else f"Only {free} days were free before {name}, so review is "
                "split across those."
            )
        else:
            lines.append(
                f"{name} review is on {days}, the days with room left around "
                "your other work and limits."
            )
    return lines


def _overlaps_busy(session: Session, request: ScheduleRequest) -> bool:
    """Report whether a block now collides with busy or blocked time."""
    return any(
        session.start < busy.end and busy.start < session.end for busy in request.busy
    )


def _outside_study_hours(session: Session, request: ScheduleRequest) -> bool:
    """Report whether a block no longer fits inside any study window."""
    windows = request.study_windows
    return windows is not None and not any(
        window.start <= session.start and session.end <= window.end
        for window in windows
    )


@dataclass(frozen=True, order=True)
class _MoveReason:
    """Why a block left its old time; a lower ``rank`` is the stronger reason.

    ``rest`` reasons name a rest rule and read "<rule>, so this moved";
    the others read "moved ... because <text>".
    """

    rank: int
    text: str
    rest: bool = False


def _move_reason(previous: Session, request: ScheduleRequest) -> _MoveReason:
    """Name the input change that displaced a block from its old time."""
    if _overlaps_busy(previous, request):
        return _MoveReason(0, "its old time now overlaps busy or blocked time")
    if not request.rest_allowed_once and (
        found := request.rest.first_rest(
            previous.start, previous.end, ZoneInfo(request.timezone)
        )
    ):
        # Named from the first rest minute itself, so a block that runs into
        # a day off or a meal names that day or meal.
        rule, local = found
        return _MoveReason(1, rest_reason(request.rest, rule, local), rest=True)
    if _outside_study_hours(previous, request):
        return _MoveReason(2, "its old time is now outside your study hours")
    return _MoveReason(3, "other changes needed that time")


_PAIR = 2
_WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


def _wall(value: time) -> str:
    """Format a wall-clock time as ``8:30 AM``."""
    return f"{value.hour % HALF_DAY or HALF_DAY}:{value.minute:02d} " + (
        "AM" if value.hour < HALF_DAY else "PM"
    )


def _wall_range(meal: MealWindow) -> str:
    """Format a meal window as ``12:00-1:00 PM`` (one AM/PM when shared)."""
    end = _wall(meal.end)
    if (meal.start.hour < HALF_DAY) == (meal.end.hour < HALF_DAY):
        return f"{_wall(meal.start).rsplit(' ', 1)[0]}-{end}"
    return f"{_wall(meal.start)}-{end}"


def _and(parts: Sequence[str]) -> str:
    """Join items as ``a``, ``a and b`` or ``a, b, and c``."""
    # A pair needs no serial comma.
    if len(parts) <= _PAIR:
        return " and ".join(parts)
    return ", ".join(parts[:-1]) + ", and " + parts[-1]


def rest_summary(rest: RestRules) -> str:
    """Describe the rest rules in one phrase, as plans and messages quote them.

    For example ``Sundays off, 12:00-1:00 PM kept free for meals, and no
    study after 10:00 PM``.
    """
    parts: list[str] = []
    if rest.days_off:
        parts.append(_and([f"{_WEEKDAYS[day]}s" for day in rest.days_off]) + " off")
    if rest.meals:
        parts.append(
            _and([_wall_range(meal) for meal in rest.meals]) + " kept free for meals"
        )
    if rest.no_study_before is not None:
        parts.append(f"no study before {_wall(rest.no_study_before)}")
    if rest.no_study_after is not None:
        parts.append(f"no study after {_wall(rest.no_study_after)}")
    return _and(parts)


def rest_reason(rest: RestRules, rule: RestRule, local: datetime) -> str:
    """Name one rule as the reason a moment is kept free.

    ``local`` is the moment in the plan's time zone, so a day off reads
    "Sunday is your day off" and a meal names its own window.
    """
    if rule is RestRule.DAY_OFF:
        return f"{_WEEKDAYS[local.weekday()]} is your day off"
    if rule is RestRule.MEAL:
        meal = next((m for m in rest.meals if m.covers(local.time())), None)
        window = _wall_range(meal) if meal else "that time"
        return f"{window} is kept free for meals"
    if rule is RestRule.NO_STUDY_AFTER and rest.no_study_after is not None:
        return f"you don't study after {_wall(rest.no_study_after)}"
    if rest.no_study_before is not None:
        return f"you don't study before {_wall(rest.no_study_before)}"
    return "that time is rest time"


def _rest_place(rest: RestRules, rule: RestRule, local: datetime) -> str:
    """Say where borrowed rest time was: ``Sunday, your day off`` and so on."""
    if rule is RestRule.DAY_OFF:
        return f"{_WEEKDAYS[local.weekday()]}, your day off"
    if rule is RestRule.MEAL:
        return rest_reason(rest, rule, local).replace(" is kept free for", " for")
    if rule is RestRule.NO_STUDY_AFTER and rest.no_study_after is not None:
        return f"after {_wall(rest.no_study_after)}"
    if rest.no_study_before is not None:
        return f"before {_wall(rest.no_study_before)}"
    return "rest time"


def explain_rest(request: ScheduleRequest, sessions: Sequence[Session]) -> list[str]:
    """Say what rest a plan keeps, or what it borrowed when allowed once.

    Empty without rest rules. Otherwise one line: the rules the plan kept,
    or, for an "allow this once" plan, how much rest time it used and where
    (it uses rest time only where nothing else was left).
    """
    rest = request.rest
    if rest.is_empty:
        return []
    if not request.rest_allowed_once:
        return [f"Your rest is protected: {rest_summary(rest)}."]
    zone = ZoneInfo(request.timezone)
    minutes = 0
    places: list[str] = []
    # Count and name rest time minute by minute, so a session that is only
    # partly rest time, or runs into a day off, is reported exactly.
    for session in sorted(sessions, key=lambda s: s.start):
        moment = session.start
        while moment < session.end:
            local = moment.astimezone(zone)
            if (rule := rest.rule_at(local)) is not None:
                minutes += 1
                place = _rest_place(rest, rule, local)
                if place not in places:
                    places.append(place)
            moment = moment.replace(second=0, microsecond=0) + MINUTE
    if not minutes:
        return ["This plan didn't need any of your rest time after all."]
    return [
        f"Just this once, this plan uses {duration_words(minutes)} of your rest "
        f"time ({'; '.join(places)}). Your rest rules apply again to your next "
        "plan."
    ]


def local_range(session: Session, timezone: str) -> str:
    """Format a session as ``Wed, Nov 25, 2:00-4:00 PM``.

    AM or PM is named once when both ends share it; the end gets its own date
    when it falls on another day.
    """
    zone = ZoneInfo(timezone)
    start, end = session.start.astimezone(zone), session.end.astimezone(zone)
    if end.date() != start.date():
        return f"{local_label(start, timezone)}-{local_label(end, timezone)}"
    shared = _is_am(start) == _is_am(end)
    return f"{local_day(start)}, {_clock(start, meridiem=not shared)}-{_clock(end)}"


def merged_sessions(sessions: Sequence[Session]) -> list[Session]:
    """Merge back-to-back blocks, ordering ties on start by task for determinism."""
    return sorted(session_blocks(sessions), key=lambda s: (s.start, s.task_id))


def grouped_moves(moves: Sequence[MovedSession]) -> list[list[MovedSession]]:
    """Group moves whose old and new blocks both continue the previous move."""
    groups: list[list[MovedSession]] = []
    for move in sorted(
        moves, key=lambda m: (m.current.start, m.previous.start, m.current.task_id)
    ):
        last = groups[-1][-1] if groups else None
        if (
            last is not None
            and last.current.task_id == move.current.task_id
            and last.current.end == move.current.start
            and last.previous.end == move.previous.start
        ):
            groups[-1].append(move)
        else:
            groups.append([move])
    return groups


def explain_changes(
    changes: PlanDiff, request: ScheduleRequest, titles: Mapping[str, str]
) -> list[str]:
    """Describe each moved, added and removed future session in one sentence.

    Back-to-back 30-minute blocks of one task are reported as a single session,
    as the UI shows them. Lines are ordered moved, added, removed, each by time.
    """
    zone = request.timezone
    lines: list[str] = []
    for group in grouped_moves(changes.moved):
        title = titles.get(group[0].current.task_id, "Study block")
        previous = session_blocks(m.previous for m in group)[0]
        current = session_blocks(m.current for m in group)[0]
        # Report the strongest reason found on any block of the run.
        reason = min(_move_reason(m.previous, request) for m in group)
        span = f"from {local_range(previous, zone)} to {local_range(current, zone)}"
        if reason.rest:
            # Name the rest rule first: "Sunday is your day off, so this moved".
            lines.append(f"{title}: {reason.text}, so this moved {span}.")
        else:
            lines.append(f"{title}: moved {span} because {reason.text}.")
    for session in merged_sessions(changes.added):
        title = titles.get(session.task_id, "Study block")
        lines.append(f"{title}: added {local_range(session, zone)}.")
    for session in merged_sessions(changes.removed):
        title = titles.get(session.task_id, "Study block")
        lines.append(
            f"{title}: removed {local_range(session, zone)}; it is no longer "
            "needed or no longer fits."
        )
    return lines


def explain_order(
    request: ScheduleRequest,
    sessions: Sequence[Session],
    titles: Mapping[str, str],
) -> list[str]:
    """Say which planned work waits for other planned work (stage order).

    Only links where both tasks have planned blocks are described, since the
    plan only orders those. A simple chain (each step after exactly one other,
    as an assignment's stages are) reads as one line in planned order; any
    other task with links gets its own line naming what it follows.
    """
    planned = {session.task_id for session in sessions}
    before = {
        task.id: sorted(p for p in task.prerequisite_ids if p in planned)
        for task in request.tasks
        if task.id in planned
    }
    after: dict[str, list[str]] = {task_id: [] for task_id in before}
    for task_id, prerequisites in before.items():
        for prerequisite in prerequisites:
            after[prerequisite].append(task_id)
    first = {
        task_id: min(s.start for s in sessions if s.task_id == task_id)
        for task_id in before
    }

    def name(task_id: str) -> str:
        return titles.get(task_id, "an assignment")

    lines: list[str] = []
    covered: set[str] = set()
    heads = sorted(
        (t for t in before if not before[t] and after[t]), key=first.__getitem__
    )
    for head in heads:
        chain = [head]
        while len(after[chain[-1]]) == 1 and len(before[after[chain[-1]][0]]) == 1:
            chain.append(after[chain[-1]][0])
        if len(chain) > 1 and len(after[chain[-1]]) == 0:
            covered.update(chain[1:])
            lines.append(
                "In order: "
                + ", then ".join(name(t) for t in chain)
                + ". Each starts once the one before is planned to finish."
            )
    for task_id in sorted(before, key=first.__getitem__):
        if before[task_id] and task_id not in covered:
            names = sorted(name(p) for p in before[task_id])
            joined = (
                names[0]
                if len(names) == 1
                else (", ".join(names[:-1]) + " and " + names[-1])
            )
            verb = "is" if len(names) == 1 else "are"
            lines.append(
                f"{name(task_id)} starts once {joined} {verb} planned to finish."
            )
    return lines


def explain_waiting(waiting: Sequence[str], titles: Mapping[str, str]) -> list[str]:
    """Say which later steps are held back until the steps before them are done.

    ``waiting`` are task ids the intake adapter left out of this plan because
    an earlier step is unfinished (``IntakeScheduleRequest.waiting``).
    """
    if not waiting:
        return []
    names = [titles.get(task_id, "an assignment") for task_id in waiting]
    joined = (
        names[0] if len(names) == 1 else (", ".join(names[:-1]) + " and " + names[-1])
    )
    return [
        f"Up next, once the steps before them are done: {joined}. They aren't "
        "planned yet; make the plan again as you finish each step."
    ]
