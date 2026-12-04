"""Replan remaining work while preserving recorded completed sessions."""

from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import chain

from .models import ScheduleRequest, Session, normalize_future_sessions
from .solver import DEFAULT_TIME_LIMIT_SECONDS, SolveResult, SolveStatus, solve_schedule


@dataclass(frozen=True)
class MovedSession:
    """The old and new block for the same task."""

    previous: Session
    current: Session


@dataclass(frozen=True)
class PlanDiff:
    """Changes to future sessions in a validated replan."""

    moved: tuple[MovedSession, ...] = ()
    added: tuple[Session, ...] = ()
    removed: tuple[Session, ...] = ()


@dataclass(frozen=True)
class ReplanResult:
    """The scheduling outcome, completed records, and any verified changes."""

    schedule: SolveResult
    completed_sessions: tuple[Session, ...]
    changes: PlanDiff | None = None


def replan_schedule(
    request: ScheduleRequest,
    *,
    previous_sessions: Sequence[Session] = (),
    time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS,
    deterministic_time_limit: float | None = None,
    triage: bool = False,
) -> ReplanResult:
    """Solve remaining work and describe changes to the previous future plan.

    The limits and ``triage`` are passed to :func:`solve_schedule` unchanged;
    a triage plan's changes are described like a complete plan's.
    """
    previous = tuple(previous_sessions)
    schedule = solve_schedule(
        request,
        time_limit_seconds=time_limit_seconds,
        preferred_sessions=previous,
        deterministic_time_limit=deterministic_time_limit,
        triage=triage,
    )
    changes = None
    if schedule.status in (
        SolveStatus.FEASIBLE,
        SolveStatus.OPTIMAL,
        SolveStatus.TRIAGE,
    ):
        changes = plan_changes(previous, schedule.sessions, request.now)
    return ReplanResult(schedule, request.completed_sessions, changes)


def _session_order(session: Session) -> tuple[datetime, str]:
    """Sort sessions chronologically with a stable task order at equal times."""
    return session.start, session.task_id


def plan_changes(
    previous: Sequence[Session], current: Sequence[Session], now: datetime
) -> PlanDiff:
    """Keep exact matches and pair the remaining blocks of each task by time.

    Only blocks starting at or after ``now`` take part. A block that has
    already started, including one in progress at replan time, is history:
    it is neither kept nor reported as removed, and the solver cannot reuse
    it. Its work still counts as remaining until the student logs progress.
    """
    before = normalize_future_sessions(previous, now)
    after = normalize_future_sessions(current, now)
    unmatched: dict[str, deque[Session]] = defaultdict(deque)
    for session in sorted(before - after, key=_session_order):
        unmatched[session.task_id].append(session)

    added: list[Session] = []
    moved: list[MovedSession] = []
    for session in sorted(after - before, key=_session_order):
        earlier = unmatched.get(session.task_id)
        if earlier:
            moved.append(MovedSession(earlier.popleft(), session))
        else:
            added.append(session)

    removed = sorted(chain.from_iterable(unmatched.values()), key=_session_order)
    return PlanDiff(tuple(moved), tuple(added), tuple(removed))
