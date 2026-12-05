"""Exam split: spaced review for exams, and no harm to deadline work.

Each case plans one window holding at least one exam or quiz
(``Task.kind``), in a real IANA zone, and plans it a second time with every
exam marked as ordinary work, as the planner did before spacing existed.

A case passes when:

* the plan validates with the scheduling validator and with the oracle's own
  checker (a partial plan for triage, each head start capped at its target);
* deadline work is not harmed: the same outcome as the plain plan, the same
  importance-weighted triage shortfall, no more night blocks, and every
  in-window assignment fully planned whenever the plan is complete;
* no planned minute falls in rest time (the oracle's ``in_rest``);
* each exam is spread (``scheduling.spacing.exam_spacing``) exactly when the
  case expects it: three or more days, no day above 40%, when time allows.

The spacing metric is advisory: it is reported for both plans (the largest
share of an exam's review on one day and the number of days holding it), so
the effect of spacing is visible, but the validator never rejects a plan
for it.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from scheduling.models import (
    BLOCK_MINUTES,
    BusyInterval,
    Importance,
    RestRules,
    ScheduleRequest,
    Session,
    Task,
    TaskKind,
)
from scheduling.solver import SolveResult, SolveStatus, is_night, solve_schedule
from scheduling.spacing import ExamSpacing, exam_spacing
from scheduling.validation import validate_schedule, weighted_shortfall

from .oracle import check, in_rest

NEW_YORK = "America/New_York"
START = date(2026, 12, 7)  # A Monday.
EXAM = TaskKind.EXAM
PLANNED = (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL)


@dataclass(frozen=True)
class ExamCase:
    """A request with exams, whether to triage, and which exams should spread."""

    case_id: str
    request: ScheduleRequest
    spread: tuple[str, ...]
    triage: bool = False


@dataclass(frozen=True)
class ExamRow:
    """How one exam is spread with spacing and without (advisory)."""

    task_id: str
    spread: bool
    max_day_share: float
    days: int
    plain_max_day_share: float
    plain_days: int


@dataclass(frozen=True)
class ExamResult:
    """One case's outcome (see the module docstring)."""

    case_id: str
    status: str
    valid: bool
    deadline_preserved: bool
    rest_kept: bool
    night_blocks: int
    plain_night_blocks: int
    exams: tuple[ExamRow, ...]
    passed: bool


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    """Return a New York wall-clock time on the window's ``day`` as UTC."""
    local = datetime.combine(START + timedelta(days=day), time(hour, minute))
    return local.replace(tzinfo=ZoneInfo(NEW_YORK)).astimezone(UTC)


def _request(
    *tasks: Task,
    busy: tuple[BusyInterval, ...] = (),
    rest: RestRules | None = None,
    daily_max_minutes: int | None = None,
) -> ScheduleRequest:
    """Build a New York request for the window starting Monday, December 7."""
    return ScheduleRequest(
        START,
        NEW_YORK,
        _at(0, 0),
        tasks,
        busy=busy,
        rest=rest or RestRules(),
        daily_max_minutes=daily_max_minutes,
    )


def _whole_days(days: Sequence[int]) -> tuple[BusyInterval, ...]:
    """Fill whole local days with busy time."""
    return tuple(BusyInterval(_at(day, 0), _at(day + 1, 0)) for day in days)


def exam_cases() -> tuple[ExamCase, ...]:
    """Return the exam split's cases."""
    return (
        ExamCase(
            "lone-midterm",
            _request(Task("midterm", _at(6, 9), 360, kind=EXAM)),
            ("midterm",),
        ),
        ExamCase(
            "midterm-after-deadlines",
            _request(
                Task("essay", _at(2, 17), 600),
                Task("lab", _at(4, 12), 240),
                Task("midterm", _at(6, 9), 480, kind=EXAM),
            ),
            ("midterm",),
        ),
        ExamCase(
            "two-exams-and-an-essay",
            _request(
                Task("quiz", _at(3, 10), 120, kind=EXAM),
                Task("essay", _at(5, 17), 480),
                Task("midterm", _at(8, 9), 600, kind=EXAM),
            ),
            ("quiz", "midterm"),
        ),
        ExamCase(
            "only-two-free-days",
            _request(
                Task("midterm", _at(5, 12), 360, kind=EXAM),
                busy=_whole_days(range(1, 5)),
            ),
            (),
        ),
        ExamCase(
            "days-off-and-daily-limit",
            _request(
                Task("midterm", _at(6, 9), 480, kind=EXAM),
                rest=RestRules(days_off=(1, 3), no_study_after=time(21)),
                daily_max_minutes=120,
            ),
            ("midterm",),
        ),
        ExamCase(
            "head-start-final",
            _request(
                Task("essay", _at(4, 17), 300),
                Task("final", _at(27, 9), 1200, kind=EXAM),
            ),
            ("final",),
        ),
        ExamCase(
            "staged-exam",
            _request(
                Task("notes", _at(4, 17), 180),
                Task("midterm", _at(7, 9), 480, ("notes",), kind=EXAM),
            ),
            ("midterm",),
        ),
        ExamCase(
            "triage-with-an-exam",
            _request(
                Task("essay", _at(1, 23), 900, importance=Importance.HIGH),
                Task("midterm", _at(2, 9), 900, kind=EXAM),
                Task("reading", _at(2, 9), 300, importance=Importance.LOW),
                busy=tuple(
                    BusyInterval(_at(day, 9), _at(day, 21)) for day in range(14)
                ),
                daily_max_minutes=360,
            ),
            (),
            triage=True,
        ),
    )


def _plain(request: ScheduleRequest) -> ScheduleRequest:
    """Return the request with every exam marked as ordinary work."""
    return replace(
        request,
        tasks=tuple(replace(t, kind=TaskKind.ASSIGNMENT) for t in request.tasks),
    )


def _nights(request: ScheduleRequest, sessions: Sequence[Session]) -> int:
    """Count planned blocks that start at local night."""
    return sum(
        (s.end - s.start) // timedelta(minutes=BLOCK_MINUTES)
        for s in sessions
        if is_night(s.start, request.timezone)
    )


def _valid(request: ScheduleRequest, result: SolveResult) -> bool:
    """Validate with the scheduler's validator and the oracle's checker."""
    if result.status not in (*PLANNED, SolveStatus.TRIAGE):
        return False
    triage = result.status is SolveStatus.TRIAGE
    targets = request.head_start_targets()
    capped = replace(
        request,
        tasks=tuple(
            replace(t, remaining_minutes=targets[t.id] * BLOCK_MINUTES)
            if t.id in targets
            else t
            for t in request.tasks
        ),
    )
    return not validate_schedule(
        request, result.sessions, partial=triage
    ) and not check(capped, result.sessions, partial=triage or bool(targets))


def _row(spaced: ExamSpacing, plain: ExamSpacing | None) -> ExamRow:
    """Pair one exam's spacing with and without spacing."""
    return ExamRow(
        spaced.task_id,
        spaced.spread,
        spaced.max_day_share,
        len(spaced.days),
        plain.max_day_share if plain else 0.0,
        len(plain.days) if plain else 0,
    )


def assess_exam(case: ExamCase, spaced: SolveResult, plain: SolveResult) -> ExamResult:
    """Score one case (see the module docstring)."""
    request = case.request
    targets = request.head_start_targets()
    complete = spaced.status in PLANNED
    # Only a plan can preserve anything: two unresolved solves are not a match.
    preserved = (
        spaced.status in (*PLANNED, SolveStatus.TRIAGE)
        and spaced.status == plain.status
        and weighted_shortfall(request, spaced.sessions)
        == weighted_shortfall(request, plain.sessions)
        and _nights(request, spaced.sessions) <= _nights(request, plain.sessions)
        and all(
            sum(
                (s.end - s.start) // timedelta(minutes=BLOCK_MINUTES)
                for s in spaced.sessions
                if s.task_id == task.id
            )
            == task.required_blocks
            for task in request.tasks
            if complete and not task.is_exam and task.id not in targets
        )
    )
    rest_kept = not any(in_rest(request, s.start, s.end) for s in spaced.sessions)
    before = {item.task_id: item for item in exam_spacing(request, plain.sessions)}
    rows = tuple(
        _row(item, before.get(item.task_id))
        for item in exam_spacing(request, spaced.sessions)
    )
    valid = _valid(request, spaced)
    spread_as_expected = {row.task_id for row in rows if row.spread} == set(case.spread)
    return ExamResult(
        case.case_id,
        spaced.status.value,
        valid,
        preserved,
        rest_kept,
        _nights(request, spaced.sessions),
        _nights(request, plain.sessions),
        rows,
        valid and preserved and rest_kept and spread_as_expected,
    )


def run_exam(
    cases: Sequence[ExamCase],
    *,
    time_limit_seconds: float,
    deterministic_limit: float,
) -> tuple[ExamResult, ...]:
    """Solve every case with spacing and without, and score it."""
    rows = []
    for case in cases:
        spaced, plain = (
            solve_schedule(
                request,
                time_limit_seconds=time_limit_seconds,
                deterministic_time_limit=deterministic_limit,
                triage=case.triage,
            )
            for request in (case.request, _plain(case.request))
        )
        rows.append(assess_exam(case, spaced, plain))
    return tuple(rows)


def exam_summary(rows: Sequence[ExamResult]) -> dict[str, int | float]:
    """Total the checks and average the advisory spacing metric."""
    exams = [exam for row in rows for exam in row.exams]

    def mean(values: Sequence[float]) -> float:
        return round(sum(values) / len(values), 3) if values else 0.0

    return {
        "cases": len(rows),
        "passed": sum(row.passed for row in rows),
        "valid": sum(row.valid for row in rows),
        "deadline_preserved": sum(row.deadline_preserved for row in rows),
        "rest_kept": sum(row.rest_kept for row in rows),
        "exams": len(exams),
        "exams_spread": sum(exam.spread for exam in exams),
        "mean_max_day_share": mean([exam.max_day_share for exam in exams]),
        "plain_mean_max_day_share": mean([e.plain_max_day_share for e in exams]),
        "mean_review_days": mean([exam.days for exam in exams]),
        "plain_mean_review_days": mean([exam.plain_days for exam in exams]),
    }
