"""Replan remaining work while preserving recorded completed sessions."""

from dataclasses import dataclass

from .models import ScheduleRequest, Session
from .solver import DEFAULT_TIME_LIMIT_SECONDS, SolveResult, solve_schedule


@dataclass(frozen=True)
class ReplanResult:
    """The future scheduling outcome and the original completed records."""

    schedule: SolveResult
    completed_sessions: tuple[Session, ...]


def replan_schedule(
    request: ScheduleRequest, *, time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS
) -> ReplanResult:
    """Solve a revised snapshot using the caller's confirmed remaining effort."""
    schedule = solve_schedule(request, time_limit_seconds=time_limit_seconds)
    return ReplanResult(schedule, request.completed_sessions)
