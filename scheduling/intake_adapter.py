"""Convert confirmed intake workspace data into scheduling inputs."""

from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import TYPE_CHECKING

from .models import BusyInterval, ScheduleRequest, Task

if TYPE_CHECKING:
    from intake.api import PlanningInputs


@dataclass(frozen=True)
class IntakeScheduleRequest:
    """An in-scope scheduling request and the IDs excluded by its window."""

    request: ScheduleRequest
    excluded_task_ids: tuple[str, ...]


def request_from_intake(
    inputs: "PlanningInputs", *, start_date: date, timezone: str, now: datetime
) -> IntakeScheduleRequest:
    """Adapt tasks and busy times returned by intake.api.planning_inputs.

    The deadline window starts at local midnight and ends just before the
    midnight after the fourteenth day. In-scope overdue tasks stay in the
    request so the solver can detect infeasibility. Use the confirmed effort
    in minutes and let the scheduler round to blocks.
    """
    request = ScheduleRequest(
        start_date=start_date,
        timezone=timezone,
        now=now,
        tasks=tuple(
            Task(task["id"], datetime.fromisoformat(task["due"]), task["minutes"])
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
        if request.window_start <= task.due < request.window_end:
            included.append(task)
        else:
            excluded.append(task.id)
    if excluded:
        request = replace(request, tasks=tuple(included))
    return IntakeScheduleRequest(request, tuple(excluded))
