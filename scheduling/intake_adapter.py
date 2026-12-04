"""Convert confirmed intake workspace data into scheduling inputs."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from .models import (
    WINDOW_DAYS,
    BusyInterval,
    Importance,
    LoggedWork,
    ScheduleRequest,
    Task,
    as_utc,
)

if TYPE_CHECKING:
    from intake.api import PlanningInputs


@dataclass(frozen=True)
class IntakeScheduleRequest:
    """An in-scope scheduling request and the IDs excluded by its window.

    Only work due before the window starts is excluded; work due after it
    ends stays in the request with a head-start target (see
    ``ScheduleRequest.head_start_targets``).
    """

    request: ScheduleRequest
    excluded_task_ids: tuple[str, ...]


def logged_by_day(
    entries: Iterable[tuple[datetime, int]], *, start_date: date, timezone: str
) -> tuple[LoggedWork, ...]:
    """Total logged minutes per local day of the planning window.

    ``entries`` are (recorded instant, minutes) pairs from intake work logs.
    Each entry counts on the local day, in ``timezone``, when it was logged.
    Entries outside the 14-day window cannot affect any remaining capacity.
    """
    zone = ZoneInfo(timezone)
    last = start_date + timedelta(days=WINDOW_DAYS - 1)
    totals: dict[date, int] = {}
    for recorded, minutes in entries:
        day = as_utc(recorded).astimezone(zone).date()
        if start_date <= day <= last and minutes > 0:
            totals[day] = totals.get(day, 0) + minutes
    return tuple(LoggedWork(day, minutes) for day, minutes in sorted(totals.items()))


def request_from_intake(
    inputs: "PlanningInputs",
    *,
    start_date: date,
    timezone: str,
    now: datetime,
    logged: Iterable[tuple[datetime, int]] = (),
) -> IntakeScheduleRequest:
    """Adapt tasks and busy times returned by intake.api.planning_inputs.

    The deadline window starts at local midnight and ends at the midnight
    after the fourteenth day. Tasks due before it starts are excluded; tasks
    due later than its end stay in the request, and the solver gives them a
    fair-share head start instead of requiring all of their work. In-scope
    overdue tasks stay in the request so the solver can detect infeasibility.
    Use the confirmed effort in minutes and let the scheduler round to
    blocks. ``logged`` work entries (recorded instant, minutes) count against
    their local day's daily limit.
    A task's ``priority`` (low, normal or high) becomes its importance.
    """
    request = ScheduleRequest(
        start_date=start_date,
        timezone=timezone,
        now=now,
        tasks=tuple(
            Task(
                task["id"],
                datetime.fromisoformat(task["due"]),
                task["minutes"],
                importance=Importance(task["priority"]),
            )
            for task in inputs["tasks"]
        ),
        busy=tuple(
            BusyInterval(
                datetime.fromisoformat(interval["start"]),
                datetime.fromisoformat(interval["end"]),
            )
            for interval in inputs["busy"]
        ),
    )
    included: list[Task] = []
    excluded: list[str] = []
    for task in request.tasks:
        if request.window_start <= task.due:
            included.append(task)
        else:
            excluded.append(task.id)
    # The request above validated the time zone, so the days resolve safely.
    days = logged_by_day(logged, start_date=start_date, timezone=timezone)
    if excluded or days:
        request = replace(request, tasks=tuple(included), logged_work=days)
    return IntakeScheduleRequest(request, tuple(excluded))
