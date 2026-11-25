"""Verify candidate plans independently of the scheduling solver."""

from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from .models import (
    BLOCK,
    SECOND,
    SECONDS_PER_MINUTE,
    ScheduleRequest,
    Session,
    Task,
    as_utc,
)


class ViolationCode(StrEnum):
    """Constraint that a candidate plan violates."""

    INVALID_SESSION = "invalid_session"
    UNKNOWN_TASK = "unknown_task"
    OUTSIDE_WINDOW = "outside_window"
    PAST = "past"
    TIME_GRID = "time_grid"
    OVERLAP = "overlap"
    BUSY = "busy"
    OUTSIDE_STUDY_WINDOWS = "outside_study_windows"
    DAILY_LIMIT = "daily_limit"
    PREREQUISITE = "prerequisite"
    DEADLINE = "deadline"
    EFFORT = "effort"


@dataclass(frozen=True)
class Violation:
    """One failing constraint and the affected task or local day."""

    code: ViolationCode
    task_id: str | None = None
    day: date | None = None
    prerequisite_id: str | None = None


def validate_schedule(
    request: ScheduleRequest, sessions: Sequence[Session]
) -> tuple[Violation, ...]:
    """Return violations found in a complete candidate plan, or an empty tuple."""
    issues: list[Violation] = []
    normalized: list[Session] = []
    for session in sessions:
        try:
            start, end = as_utc(session.start), as_utc(session.end)
        except (ValueError, OverflowError):
            issues.append(Violation(ViolationCode.INVALID_SESSION, session.task_id))
            continue
        if end <= start:
            issues.append(Violation(ViolationCode.INVALID_SESSION, session.task_id))
            continue
        normalized.append(Session(session.task_id, start, end))

    tasks = {task.id: task for task in request.tasks}
    last_end: datetime | None = None
    for session in sorted(normalized, key=lambda candidate: candidate.start):
        if last_end is not None and session.start < last_end:
            issues.append(Violation(ViolationCode.OVERLAP, session.task_id))
        last_end = session.end if last_end is None else max(last_end, session.end)
        issues.extend(_session_violations(request, session, tasks.get(session.task_id)))

    blocks = Counter(
        session.task_id
        for session in normalized
        if session.end - session.start == BLOCK
    )
    for task in request.tasks:
        if blocks[task.id] != task.required_blocks:
            issues.append(Violation(ViolationCode.EFFORT, task.id))
    issues.extend(_prerequisite_violations(tasks, normalized, blocks))
    issues.extend(_daily_violations(request, normalized))
    return tuple(issues)


def _session_violations(
    request: ScheduleRequest, session: Session, task: Task | None
) -> Iterator[Violation]:
    """Check a positive, UTC-normalized interval against the fixed inputs."""
    task_id = session.task_id
    if session.start < request.window_start or session.end > request.window_end:
        yield Violation(ViolationCode.OUTSIDE_WINDOW, task_id)
    if session.start < request.now:
        yield Violation(ViolationCode.PAST, task_id)
    if (
        session.end - session.start != BLOCK
        or (session.start - request.window_start) % BLOCK != timedelta()
    ):
        yield Violation(ViolationCode.TIME_GRID, task_id)
    if any(
        session.start < busy.end and busy.start < session.end for busy in request.busy
    ):
        yield Violation(ViolationCode.BUSY, task_id)
    windows = request.study_windows
    if windows is not None and not any(
        window.start <= session.start and session.end <= window.end
        for window in windows
    ):
        yield Violation(ViolationCode.OUTSIDE_STUDY_WINDOWS, task_id)
    if task is None:
        yield Violation(ViolationCode.UNKNOWN_TASK, task_id)
    elif session.end > task.due:
        yield Violation(ViolationCode.DEADLINE, task_id)


def _daily_violations(
    request: ScheduleRequest, sessions: Sequence[Session]
) -> Iterator[Violation]:
    """Check actual elapsed work in each local day."""
    limit = request.daily_max_minutes
    if limit is None:
        return
    for day, start, end in request.local_days():
        seconds = sum(
            max(0, (min(end, session.end) - max(start, session.start)) // SECOND)
            for session in sessions
        )
        if seconds > limit * SECONDS_PER_MINUTE:
            yield Violation(ViolationCode.DAILY_LIMIT, day=day)


def _prerequisite_violations(
    tasks: dict[str, Task], sessions: Sequence[Session], blocks: Counter[str]
) -> Iterator[Violation]:
    """Verify complete prerequisite work before the first dependent session."""
    by_task: dict[str, list[Session]] = defaultdict(list)
    for session in sessions:
        by_task[session.task_id].append(session)
    for task in tasks.values():
        if not task.prerequisite_ids or task.id not in by_task:
            continue
        first_start = min(session.start for session in by_task[task.id])
        for prerequisite_id in task.prerequisite_ids:
            required = tasks[prerequisite_id].required_blocks
            if required == 0:
                continue
            if blocks[prerequisite_id] < required or any(
                session.end > first_start for session in by_task[prerequisite_id]
            ):
                yield Violation(
                    ViolationCode.PREREQUISITE, task.id, prerequisite_id=prerequisite_id
                )
