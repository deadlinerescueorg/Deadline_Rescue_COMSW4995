"""Staged split: assignments broken into ordered stages, planned end to end.

Each case is a workspace as intake saves it (tasks with ``prerequisites``
links, as the stage routes write them) and goes through the real intake
adapter (``scheduling.intake_adapter.request_from_intake``), so the rules for
links to work due after the window are exercised too: the first open stage
of later work gets a head start and the stages after it wait.

A case passes when:

* the outcome is the expected one (a plan, or proven infeasible) and the
  oracle's independent feasibility label does not contradict it;
* a plan validates with the scheduling validator and with the oracle's own
  checker (head starts capped at their targets), and every linked task's
  blocks start after its prerequisites' planned blocks end, checked here
  from the sessions alone;
* the tasks held back as waiting are exactly the expected ones.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import cast
from zoneinfo import ZoneInfo

from intake.api import PlanningInputs, SavedTask
from scheduling.intake_adapter import IntakeScheduleRequest, request_from_intake
from scheduling.models import BLOCK_MINUTES, ScheduleRequest, Session, TimeInterval
from scheduling.solver import SolveResult, SolveStatus, solve_schedule
from scheduling.validation import validate_schedule

from .oracle import check, label

ZONE = "America/New_York"
START = date(2026, 12, 7)  # A Monday.
SATURDAY = 5  # date.weekday() of the first weekend day.
PLANNED = (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL)


@dataclass(frozen=True)
class Step:
    """One saved task: an id, its local deadline, minutes left and links."""

    task_id: str
    due: datetime
    minutes: int
    after: tuple[str, ...] = ()


@dataclass(frozen=True)
class StagedCase:
    """A workspace with staged work and what planning it should give."""

    case_id: str
    description: str
    steps: tuple[Step, ...]
    expected_status: str  # "planned" or "infeasible"
    expected_waiting: tuple[str, ...] = ()
    busy: tuple[tuple[datetime, datetime], ...] = ()
    daily_max_minutes: int | None = None
    study_hours: tuple[int, int] | None = None


@dataclass(frozen=True)
class StagedResult:
    """How one staged case was planned and checked."""

    case_id: str
    status: str
    expected_status: str
    oracle: str
    valid: bool
    order_kept: bool
    waiting: list[str]
    waiting_as_expected: bool
    planned_blocks: int
    head_start_blocks: int
    passed: bool


def _local(day: int, hour: int, minute: int = 0) -> datetime:
    """Return a local time ``day`` days after the Monday the window starts."""
    return datetime.combine(
        START + timedelta(days=day), time(hour, minute), ZoneInfo(ZONE)
    )


def _weekday_classes() -> tuple[tuple[datetime, datetime], ...]:
    """Classes 10:00-12:00 and 14:00-15:30 on the window's weekdays."""
    return tuple(
        span
        for day in range(14)
        if (START + timedelta(days=day)).weekday() < SATURDAY
        for span in (
            (_local(day, 10), _local(day, 12)),
            (_local(day, 14), _local(day, 15, 30)),
        )
    )


def staged_cases() -> tuple[StagedCase, ...]:
    """Return the fixed staged-work scenarios."""
    friday = _local(4, 17)
    later = _local(32, 17)  # Four and a half weeks out, after the window.
    return (
        StagedCase(
            "paper_this_week",
            "A research paper due Friday in four stages and its final step.",
            (
                Step("topic", friday, 60),
                Step("outline", friday, 120, ("topic",)),
                Step("draft", friday, 300, ("outline",)),
                Step("revise", friday, 120, ("draft",)),
                Step("paper", friday, 30, ("revise",)),
            ),
            "planned",
            busy=_weekday_classes(),
        ),
        StagedCase(
            "paper_with_milestones",
            "Stages with their own earlier deadlines next to a problem set, "
            "under a four-hour daily limit.",
            (
                Step("outline", _local(1, 12), 120),
                Step("draft", _local(3, 12), 300, ("outline",)),
                Step("revise", _local(7, 17), 120, ("draft",)),
                Step("paper", _local(7, 17), 30, ("revise",)),
                Step("pset", _local(2, 23), 240),
            ),
            "planned",
            busy=_weekday_classes(),
            daily_max_minutes=240,
        ),
        StagedCase(
            "two_staged_projects",
            "A lab report and an essay, each in stages, around a quiz.",
            (
                Step("data", _local(5, 17), 120),
                Step("analysis", _local(5, 17), 180, ("data",)),
                Step("lab", _local(5, 17), 60, ("analysis",)),
                Step("read", _local(8, 17), 120),
                Step("essay_draft", _local(8, 17), 240, ("read",)),
                Step("essay", _local(8, 17), 60, ("essay_draft",)),
                Step("quiz", _local(2, 9), 60),
            ),
            "planned",
            busy=_weekday_classes(),
            daily_max_minutes=300,
        ),
        StagedCase(
            "order_cannot_fit",
            "An outline due tonight comes after twelve hours of reading due "
            "Friday: each fits alone, but not in this order.",
            (
                Step("reading", friday, 720),
                Step("outline", _local(0, 20), 60, ("reading",)),
            ),
            "infeasible",
            study_hours=(9, 21),
        ),
        StagedCase(
            "far_paper_head_start",
            "A chapter due after the window: only its first stage starts now.",
            (
                Step("sources", later, 120),
                Step("chapter_outline", later, 180, ("sources",)),
                Step("chapter_draft", later, 600, ("chapter_outline",)),
                Step("chapter", later, 60, ("chapter_draft",)),
                Step("pset", _local(3, 23), 180),
            ),
            "planned",
            ("chapter_outline", "chapter_draft", "chapter"),
            busy=_weekday_classes(),
        ),
        StagedCase(
            "far_paper_next_stage",
            "The same chapter once its sources are done: the outline moves up.",
            (
                Step("sources", later, 0),
                Step("chapter_outline", later, 180, ("sources",)),
                Step("chapter_draft", later, 600, ("chapter_outline",)),
                Step("chapter", later, 60, ("chapter_draft",)),
                Step("pset", _local(3, 23), 180),
            ),
            "planned",
            ("chapter_draft", "chapter"),
            busy=_weekday_classes(),
        ),
        StagedCase(
            "milestone_then_far_draft",
            "An outline due this week; the draft due later waits for it.",
            (
                Step("outline", _local(3, 17), 120),
                Step("draft", later, 480, ("outline",)),
                Step("thesis", later, 60, ("draft",)),
            ),
            "planned",
            ("draft", "thesis"),
            busy=_weekday_classes(),
        ),
        StagedCase(
            "finished_step_drops_out",
            "Work logged on a far-off assignment used up its own estimate while "
            "its long stage is open, under a three-hour daily limit: the stage "
            "still gets a head start instead of having to fit now.",
            (
                Step("long_stage", _local(60, 17), 3000),
                Step("assignment", _local(60, 17), 0, ("long_stage",)),
            ),
            "planned",
            daily_max_minutes=180,
        ),
        StagedCase(
            "later_step_feeds_quiz",
            "Reading due later must still finish before quiz prep due this week.",
            (
                Step("reading", later, 240),
                Step("quiz_prep", _local(3, 9), 90, ("reading",)),
            ),
            "planned",
            busy=_weekday_classes(),
            daily_max_minutes=180,
        ),
    )


def _inputs(case: StagedCase) -> PlanningInputs:
    """Build the saved workspace for a case, as ``planning_inputs`` returns it."""
    tasks = [
        cast(
            "SavedTask",
            {
                "id": step.task_id,
                "title": step.task_id,
                "course": "EVAL 101",
                "due": step.due.astimezone(UTC).isoformat(),
                "timezone": ZONE,
                "minutes": step.minutes,
                "estimated_minutes": step.minutes,
                "completed_minutes": 0,
                "revision": 1,
                "priority": "normal",
                "source": "evaluation",
                "page": 1,
                "excerpt": "",
                "prerequisites": list(step.after),
                "parent": None,
                "stage": None,
            },
        )
        for step in case.steps
    ]
    busy = [
        {
            "start": start.astimezone(UTC).isoformat(),
            "end": end.astimezone(UTC).isoformat(),
            "source": "classes.ics",
        }
        for start, end in case.busy
    ]
    return cast(
        "PlanningInputs",
        {"tasks": tasks, "busy": busy, "calendars": [], "plans": []},
    )


def adapt(case: StagedCase) -> IntakeScheduleRequest:
    """Run a case's workspace through the intake adapter and its limits."""
    adapted = request_from_intake(
        _inputs(case),
        start_date=START,
        timezone=ZONE,
        now=_local(0, 8),
    )
    request = adapted.request
    if case.study_hours is not None:
        first, last = case.study_hours
        request = replace(
            request,
            study_windows=tuple(
                TimeInterval(_local(day, first), _local(day, last)) for day in range(14)
            ),
        )
    if case.daily_max_minutes is not None:
        request = replace(request, daily_max_minutes=case.daily_max_minutes)
    return replace(adapted, request=request)


def order_kept(request: ScheduleRequest, sessions: Sequence[Session]) -> bool:
    """Check from the sessions alone that no task starts before a prerequisite ends."""
    first: dict[str, datetime] = {}
    last: dict[str, datetime] = {}
    for session in sessions:
        first[session.task_id] = min(
            first.get(session.task_id, session.start), session.start
        )
        last[session.task_id] = max(last.get(session.task_id, session.end), session.end)
    return all(
        last[prerequisite] <= first[task.id]
        for task in request.tasks
        if task.id in first
        for prerequisite in task.prerequisite_ids
        if prerequisite in last
    )


def assess_staged(
    case: StagedCase, adapted: IntakeScheduleRequest, result: SolveResult
) -> StagedResult:
    """Score one plan (see the module docstring)."""
    request, sessions = adapted.request, result.sessions
    targets = request.head_start_targets()
    capped = replace(
        request,
        tasks=tuple(
            replace(task, remaining_minutes=targets[task.id] * BLOCK_MINUTES)
            if task.id in targets
            else task
            for task in request.tasks
        ),
    )
    planned = result.status in PLANNED
    # Head starts are soft, so the oracle labels the required work alone.
    oracle = label(
        replace(request, tasks=tuple(t for t in request.tasks if t.id not in targets))
    ).feasible
    valid = (
        planned
        and not validate_schedule(request, sessions)
        and not check(capped, sessions, partial=bool(targets))
    ) or (result.status is SolveStatus.INFEASIBLE and oracle is not True)
    kept = order_kept(request, sessions)
    waiting = [task_id for task_id, _ in adapted.waiting]
    status = "planned" if planned else result.status.value
    counts = Counter(session.task_id for session in sessions)
    as_expected = sorted(waiting) == sorted(case.expected_waiting)
    return StagedResult(
        case.case_id,
        status,
        case.expected_status,
        {True: "fits", False: "does_not_fit", None: "undetermined"}[oracle],
        valid,
        kept,
        waiting,
        as_expected,
        len(sessions),
        sum(counts[task_id] for task_id in targets),
        status == case.expected_status and valid and kept and as_expected,
    )


def run_staged(
    cases: Sequence[StagedCase],
    *,
    time_limit_seconds: float,
    deterministic_limit: float,
) -> tuple[StagedResult, ...]:
    """Adapt, solve and score every case."""
    results = []
    for case in cases:
        adapted = adapt(case)
        result = solve_schedule(
            adapted.request,
            time_limit_seconds=time_limit_seconds,
            deterministic_time_limit=deterministic_limit,
        )
        results.append(assess_staged(case, adapted, result))
    return tuple(results)


def staged_summary(rows: Sequence[StagedResult]) -> dict[str, int]:
    """Total the staged checks."""
    return {
        "cases": len(rows),
        "passed": sum(row.passed for row in rows),
        "valid": sum(row.valid for row in rows),
        "order_kept": sum(row.order_kept for row in rows),
        "waiting_as_expected": sum(row.waiting_as_expected for row in rows),
        "planned_blocks": sum(row.planned_blocks for row in rows),
        "head_start_blocks": sum(row.head_start_blocks for row in rows),
    }
