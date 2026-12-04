"""Head-start split: work due after the 14-day window, paced inside it.

Two parts, both deterministic:

* Snapshot cases plan one window that mixes deadline work with assignments
  due after it. A case passes when the plan validates (with the scheduling
  validator and with the oracle's own checker, each paced task capped at a
  fair share recomputed here from the request), every in-window task is
  planned exactly as it would be without the paced work (same feasibility,
  and for triage the same weighted shortfall), no head-start block is at
  night, and no day holding a head-start block passes six hours. The report
  also counts how much of the fair-share targets the plan covers.
* Rolling cases replan every morning for several weeks while the student
  does exactly the first day's plan, once with head starts and once the old
  way (work due after the window left out until it enters the window). Each
  run keeps each morning's earlier blocks where it can, as a replan does,
  and reports the heaviest day, the mornings whose plan could not fit all
  of the work in its window, any morning with no validated plan, and the
  minutes still unfinished at each deadline. Each morning's plan is also
  replanned once more with nothing changed, and the blocks that replan
  moves are counted: a stable planner moves none.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from math import ceil
from typing import Literal
from zoneinfo import ZoneInfo

from scheduling.models import (
    BLOCK_MINUTES,
    Importance,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.replan import plan_changes
from scheduling.solver import SolveResult, SolveStatus, solve_schedule
from scheduling.validation import validate_schedule, weighted_shortfall

from .oracle import check, label

LOW, NORMAL, HIGH = Importance.LOW, Importance.NORMAL, Importance.HIGH
WINDOW_DAYS = 14
# Local night hours, [23:00, 07:00), and the busiest day a head start may join.
NIGHT_START, NIGHT_END = 23, 7
SIX_HOURS_BLOCKS = 12
PLANNED = (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL, SolveStatus.TRIAGE)
# A study-hours end of 24 means the following local midnight.
MIDNIGHT = 24
Strategy = Literal["head_start", "exclude"]


@dataclass(frozen=True)
class HeadStartCase:
    """One planning window with deadline work and work due after it."""

    case_id: str
    request: ScheduleRequest
    evidence: str


@dataclass(frozen=True)
class HeadStartResult:
    """How one plan treats its deadline work and its head starts."""

    case_id: str
    status: str
    valid: bool
    in_window_preserved: bool
    target_blocks: int
    planned_blocks: int
    night_blocks: int
    over_six_hour_days: int


@dataclass(frozen=True)
class RollingCase:
    """Daily replanning over ``days`` mornings from a fixed first day.

    Each task is paired with the morning (days after the first) on which it
    is assigned, so later homework cannot be done early.
    """

    case_id: str
    timezone: str
    first_day: date
    days: int
    tasks: tuple[tuple[Task, int], ...]
    study_hours: tuple[int, int]
    evidence: str


@dataclass(frozen=True)
class RollingResult:
    """What a student following each morning's plan experiences."""

    case_id: str
    strategy: Strategy
    peak_day_minutes: int
    mornings_over_capacity: int
    failed_mornings: int
    unfinished_minutes: int
    unfinished: tuple[tuple[str, int], ...]
    # Blocks moved by replanning each morning's plan with nothing changed.
    unchanged_replan_moves: int = 0


def _midnight(day: date, zone: str) -> datetime:
    """Return local midnight starting ``day`` as a UTC instant."""
    return datetime.combine(day, time(), ZoneInfo(zone)).astimezone(UTC)


def _at(day: date, hour: int, zone: str) -> datetime:
    """Return ``hour`` o'clock local time on ``day`` as a UTC instant."""
    return datetime.combine(day, time(hour), ZoneInfo(zone)).astimezone(UTC)


def _hours(
    first: date, zone: str, start: int, end: int, days: int = WINDOW_DAYS
) -> tuple[TimeInterval, ...]:
    """Offer the same local study hours on each day from ``first``."""
    return tuple(
        TimeInterval(
            _at(first + timedelta(days=offset), start, zone),
            _at(first + timedelta(days=offset), end, zone)
            if end < MIDNIGHT
            else _midnight(first + timedelta(days=offset + 1), zone),
        )
        for offset in range(days)
    )


def _request(
    first: date,
    zone: str,
    tasks: Sequence[Task],
    *,
    study: tuple[int, int] | None = None,
    daily_max_minutes: int | None = None,
) -> ScheduleRequest:
    """Plan from local midnight on ``first``, with ``now`` at that midnight."""
    return ScheduleRequest(
        first,
        zone,
        _midnight(first, zone),
        tuple(tasks),
        study_windows=_hours(first, zone, *study) if study else None,
        daily_max_minutes=daily_max_minutes,
    )


def head_start_cases() -> tuple[HeadStartCase, ...]:
    """Build the snapshot cases; dues are local evenings or midnights."""
    cases: list[HeadStartCase] = []

    def due(first: date, zone: str, days: int, hour: int = 0) -> datetime:
        return _at(first + timedelta(days=days), hour, zone)

    first, zone = date(2026, 12, 7), "America/New_York"
    cases.append(
        HeadStartCase(
            "lone-project",
            _request(first, zone, [Task("thesis", due(first, zone, 28), 2400)]),
            "A 40-hour thesis due in four weeks and nothing else due.",
        )
    )
    cases.append(
        HeadStartCase(
            "mixed-horizons",
            _request(
                first,
                zone,
                [
                    Task("quiz", due(first, zone, 2, 18), 120, importance=HIGH),
                    Task("lab", due(first, zone, 9, 18), 300),
                    Task("essay", due(first, zone, 20, 18), 600),
                    Task("reading", due(first, zone, 42), 900, importance=LOW),
                ],
                study=(9, 22),
            ),
            "Two deadlines in the window, an essay due in three weeks and "
            "reading due in six.",
        )
    )
    first, zone = date(2026, 12, 14), "Europe/Berlin"
    cases.append(
        HeadStartCase(
            "busy-window",
            _request(
                first,
                zone,
                [
                    *(
                        Task(f"daily-{offset}", due(first, zone, offset, 20), 300)
                        for offset in range(WINDOW_DAYS)
                    ),
                    Task("project", due(first, zone, 28), 2400),
                ],
                study=(8, 20),
            ),
            "Five hours of deadline work every day leaves room for one more.",
        )
    )
    cases.append(
        HeadStartCase(
            "full-window",
            _request(
                first,
                zone,
                [
                    Task("weekly", due(first, zone, 13, 22), 14 * 60),
                    Task("project", due(first, zone, 28), 2400),
                ],
                daily_max_minutes=60,
            ),
            "Deadline work fills every day's one-hour limit.",
        )
    )
    first, zone = date(2026, 11, 30), "Asia/Kathmandu"
    cases.append(
        HeadStartCase(
            "night-only",
            _request(
                first,
                zone,
                [
                    Task("quiz", due(first, zone, 3), 60),
                    Task("project", due(first, zone, 30), 1200),
                ],
                study=(23, 24),
            ),
            "Only 23:00 to midnight is free; head starts never go at night.",
        )
    )
    cases.append(
        HeadStartCase(
            "competing-priorities",
            _request(
                first,
                zone,
                [
                    Task("hobby", due(first, zone, 28), 2400, importance=LOW),
                    Task("course", due(first, zone, 28), 2400, importance=NORMAL),
                    Task("capstone", due(first, zone, 28), 2400, importance=HIGH),
                ],
                study=(9, 11),
            ),
            "Three equal projects share two daytime hours a day.",
        )
    )
    first, zone = date(2026, 12, 7), "UTC"
    cases.append(
        HeadStartCase(
            "triage-overload",
            _request(
                first,
                zone,
                [
                    Task("exam", due(first, zone, 6, 18), 8 * 60, importance=HIGH),
                    Task("set", due(first, zone, 13, 18), 14 * 60, importance=LOW),
                    Task("thesis", due(first, zone, 28), 2400, importance=HIGH),
                ],
                daily_max_minutes=60,
            ),
            "Deadline work exceeds the window; the head start must not add to "
            "what is cut.",
        )
    )
    first, zone = date(2026, 10, 19), "Europe/Berlin"
    cases.append(
        HeadStartCase(
            "dst-week",
            _request(
                first,
                zone,
                [
                    Task("memo", due(first, zone, 5, 17), 180),
                    Task("portfolio", due(first, zone, 17, 12), 1800),
                ],
                study=(8, 23),
            ),
            "The window spans the October clock change.",
        )
    )
    return tuple(cases)


def rolling_cases() -> tuple[RollingCase, ...]:
    """Build the daily-replanning cases (dues are counted from the first day)."""
    cases: list[RollingCase] = []
    first, zone = date(2026, 11, 30), "America/Chicago"

    def due(days: int, hour: int) -> datetime:
        return _at(first + timedelta(days=days), hour, zone)

    homework = tuple(
        (Task(f"set-{week}", due(7 * week + 4, 17), 480), 7 * week) for week in range(4)
    )
    cases.append(
        RollingCase(
            "crunch",
            zone,
            first,
            28,
            (*homework, (Task("project", due(24, 17), 3000), 0)),
            (17, 21),
            "Four free evening hours a day, an 8-hour problem set each Monday "
            "due Friday, and a 50-hour project due in 24 days.",
        )
    )
    exams = tuple((Task(f"exam-{day}", due(day, 9), 300), 12) for day in range(15, 21))
    cases.append(
        RollingCase(
            "exam-week",
            zone,
            first,
            22,
            (*exams, (Task("paper", due(21, 17), 2400), 0)),
            (8, 22),
            "A 40-hour paper due in three weeks, and on day 12 six exams "
            "announced for days 15 to 20, each needing five hours.",
        )
    )
    cases.append(
        RollingCase(
            "two-projects",
            zone,
            first,
            21,
            (
                *homework[:3],
                (Task("thesis", due(28, 17), 2400), 0),
                (Task("capstone", due(30, 17), 2400), 0),
            ),
            (9, 17),
            "Two 40-hour projects due after the window, whose head starts tie "
            "on cost, and an 8-hour problem set each Monday due Friday.",
        )
    )
    return tuple(cases)


def fair_share(request: ScheduleRequest) -> dict[str, int]:
    """Recompute each head-start target from the rule, independently.

    Work due after the window, with no prerequisite links, gets the
    window's share of the time from planning until its deadline, in whole
    blocks rounded up.
    """
    origin = max(request.now, request.window_start)
    window = Fraction((request.window_end - origin).total_seconds())
    linked = {p for task in request.tasks for p in task.prerequisite_ids}
    shares: dict[str, int] = {}
    for task in request.tasks:
        blocks = ceil(task.remaining_minutes / BLOCK_MINUTES)
        if (
            blocks
            and task.due > request.window_end
            and not task.prerequisite_ids
            and task.id not in linked
        ):
            until = Fraction((task.due - origin).total_seconds())
            shares[task.id] = ceil(blocks * max(window, Fraction(0)) / until)
    return shares


def _in_window(request: ScheduleRequest, shares: dict[str, int]) -> ScheduleRequest:
    """Drop the paced tasks: the request as it was before head starts."""
    return replace(
        request, tasks=tuple(task for task in request.tasks if task.id not in shares)
    )


def _night(start: datetime, zone: str) -> bool:
    hour = start.astimezone(ZoneInfo(zone)).hour
    return hour >= NIGHT_START or hour < NIGHT_END


def assess_head_start(
    case: HeadStartCase, result: SolveResult, alone: SolveResult
) -> HeadStartResult:
    """Score a plan against the oracle and the plan without the paced work."""
    request, sessions = case.request, result.sessions
    shares = fair_share(request)
    capped = replace(
        request,
        tasks=tuple(
            replace(task, remaining_minutes=shares[task.id] * BLOCK_MINUTES)
            if task.id in shares
            else task
            for task in request.tasks
        ),
    )
    triage = result.status is SolveStatus.TRIAGE
    counts = Counter(session.task_id for session in sessions)
    in_window = _in_window(request, shares)
    complete = all(
        counts[task.id] == ceil(task.remaining_minutes / BLOCK_MINUTES)
        for task in in_window.tasks
    )
    valid = (
        result.status in PLANNED
        and shares == request.head_start_targets()
        and not validate_schedule(request, sessions, partial=triage)
        and not check(capped, sessions, partial=True)
        and (triage or complete)
    )
    oracle_fits = label(in_window).feasible
    preserved = (
        complete and oracle_fits is True
        if not triage
        else oracle_fits is False
        and weighted_shortfall(request, sessions)
        == weighted_shortfall(in_window, alone.sessions)
    )
    paced = [session for session in sessions if session.task_id in shares]
    load = Counter(
        session.start.astimezone(ZoneInfo(request.timezone)).date()
        for session in sessions
    )
    paced_days = {
        session.start.astimezone(ZoneInfo(request.timezone)).date() for session in paced
    }
    return HeadStartResult(
        case.case_id,
        result.status.value,
        valid,
        preserved,
        sum(shares.values()),
        len(paced),
        sum(_night(session.start, request.timezone) for session in paced),
        sum(load[day] > SIX_HOURS_BLOCKS for day in paced_days),
    )


def _solve(
    request: ScheduleRequest,
    *,
    time_limit_seconds: float,
    deterministic_limit: float,
    previous: Sequence[Session] = (),
) -> SolveResult:
    """Plan everything if it fits, otherwise the best triage plan.

    ``previous`` future blocks are kept where possible, as a replan does
    (deadline blocks are retained; previous head-start blocks only win
    ties between equally good plans).
    """
    result = solve_schedule(
        request,
        time_limit_seconds=time_limit_seconds,
        deterministic_time_limit=deterministic_limit,
        preferred_sessions=previous,
    )
    if result.status is SolveStatus.INFEASIBLE:
        result = solve_schedule(
            request,
            time_limit_seconds=time_limit_seconds,
            deterministic_time_limit=deterministic_limit,
            preferred_sessions=previous,
            triage=True,
        )
    return result


def run_head_start(
    cases: Sequence[HeadStartCase],
    *,
    time_limit_seconds: float,
    deterministic_limit: float,
) -> tuple[HeadStartResult, ...]:
    """Plan each case, and its in-window part alone, then score the plan."""

    def plan(request: ScheduleRequest) -> SolveResult:
        return _solve(
            request,
            time_limit_seconds=time_limit_seconds,
            deterministic_limit=deterministic_limit,
        )

    return tuple(
        assess_head_start(
            case,
            plan(case.request),
            plan(_in_window(case.request, fair_share(case.request))),
        )
        for case in cases
    )


def simulate(
    case: RollingCase,
    strategy: Strategy,
    *,
    time_limit_seconds: float,
    deterministic_limit: float,
) -> RollingResult:
    """Replan each morning and do exactly that day's planned blocks.

    Each morning replans from the previous plan's remaining future blocks.
    ``exclude`` leaves out work due after each morning's window, as planning
    did before head starts. Work still left when its deadline passes counts
    as unfinished; a morning whose plan is a triage plan was over capacity,
    and one with no validated plan at all (unresolved, solver error or
    invalid) is counted separately as failed and plans no work. Each
    planned morning is replanned again from its own plan with nothing
    changed, and any block that replan moves counts against stability; if
    that replan finds no plan at all, the replay fails with ``RuntimeError``.
    """
    remaining = {task.id: task.remaining_minutes for task, _ in case.tasks}
    unfinished: dict[str, int] = {}
    peak = over = failed = churn = 0
    previous: tuple[Session, ...] = ()
    for offset in range(case.days):
        today = case.first_day + timedelta(days=offset)
        start = _midnight(today, case.timezone)
        for task, _ in case.tasks:
            if task.due <= start and task.id not in unfinished:
                unfinished[task.id] = remaining[task.id]
        window_end = _midnight(today + timedelta(days=WINDOW_DAYS), case.timezone)
        tasks = [
            replace(task, remaining_minutes=remaining[task.id])
            for task, assigned in case.tasks
            if assigned <= offset
            and task.due > start
            and remaining[task.id]
            and (strategy == "head_start" or task.due < window_end)
        ]
        request = _request(today, case.timezone, tasks, study=case.study_hours)
        result = _solve(
            request,
            time_limit_seconds=time_limit_seconds,
            deterministic_limit=deterministic_limit,
            previous=previous,
        )
        over += result.status is SolveStatus.TRIAGE
        failed += result.status not in PLANNED
        if result.status in PLANNED:
            again = _solve(
                request,
                time_limit_seconds=time_limit_seconds,
                deterministic_limit=deterministic_limit,
                previous=result.sessions,
            )
            if again.status not in PLANNED:
                # No plan at all is not "no moves"; never score it as stable.
                raise RuntimeError(
                    f"{case.case_id} ({strategy}), morning {offset}: replanning "
                    f"with nothing changed found no plan ({again.status})."
                )
            changes = plan_changes(result.sessions, again.sessions, request.now)
            churn += len(changes.moved)
        tomorrow = _midnight(today + timedelta(days=1), case.timezone)
        done: list[Session] = [s for s in result.sessions if s.start < tomorrow]
        previous = tuple(s for s in result.sessions if s.start >= tomorrow)
        peak = max(peak, len(done) * BLOCK_MINUTES)
        for session in done:
            # Each planned session is one 30-minute block.
            remaining[session.task_id] = max(
                0, remaining[session.task_id] - BLOCK_MINUTES
            )
    end = _midnight(case.first_day + timedelta(days=case.days), case.timezone)
    for task, _ in case.tasks:
        if task.id not in unfinished and task.due <= end:
            unfinished[task.id] = remaining[task.id]
    missed = tuple(sorted((key, value) for key, value in unfinished.items() if value))
    return RollingResult(
        case.case_id,
        strategy,
        peak,
        over,
        failed,
        sum(value for _, value in missed),
        missed,
        churn,
    )


def run_rolling(
    cases: Sequence[RollingCase],
    *,
    time_limit_seconds: float,
    deterministic_limit: float,
) -> tuple[RollingResult, ...]:
    """Simulate every case with head starts and the old way."""
    strategies: tuple[Strategy, ...] = ("head_start", "exclude")
    return tuple(
        simulate(
            case,
            strategy,
            time_limit_seconds=time_limit_seconds,
            deterministic_limit=deterministic_limit,
        )
        for case in cases
        for strategy in strategies
    )


def head_start_summary(
    rows: Sequence[HeadStartResult], rolling: Sequence[RollingResult]
) -> dict[str, object]:
    """Total the snapshot checks and each strategy's rolling outcomes."""
    by_strategy: dict[str, dict[str, int]] = {}
    for row in rolling:
        totals = by_strategy.setdefault(
            row.strategy,
            {
                "peak_day_minutes": 0,
                "mornings_over_capacity": 0,
                "failed_mornings": 0,
                "unfinished_minutes": 0,
                "unchanged_replan_moves": 0,
            },
        )
        totals["peak_day_minutes"] = max(
            totals["peak_day_minutes"], row.peak_day_minutes
        )
        totals["mornings_over_capacity"] += row.mornings_over_capacity
        totals["failed_mornings"] += row.failed_mornings
        totals["unfinished_minutes"] += row.unfinished_minutes
        totals["unchanged_replan_moves"] += row.unchanged_replan_moves
    return {
        "cases": len(rows),
        "valid_plans": sum(row.valid for row in rows),
        "in_window_preserved": sum(row.in_window_preserved for row in rows),
        "target_blocks": sum(row.target_blocks for row in rows),
        "planned_blocks": sum(row.planned_blocks for row in rows),
        "night_blocks": sum(row.night_blocks for row in rows),
        "over_six_hour_days": sum(row.over_six_hour_days for row in rows),
        "rolling": dict(sorted(by_strategy.items())),
    }
