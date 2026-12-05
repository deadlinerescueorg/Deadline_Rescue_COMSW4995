"""Convert confirmed intake workspace data into scheduling inputs."""

from collections.abc import Iterable, Mapping, Sequence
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
    TaskKind,
    as_utc,
)

if TYPE_CHECKING:
    from intake.api import PlanningInputs


@dataclass(frozen=True)
class IntakeScheduleRequest:
    """An in-scope scheduling request and the IDs excluded by its window.

    Only work due before the window starts is excluded; work due after it
    ends stays in the request with a head-start target (see
    ``ScheduleRequest.head_start_targets``), unless it is ``waiting`` for an
    unfinished earlier step.
    """

    request: ScheduleRequest
    excluded_task_ids: tuple[str, ...]
    # Work due after the window that waits for an unfinished earlier step
    # (see ``linked_tasks``): (task id, the step it waits for), in task order.
    waiting: tuple[tuple[str, str], ...] = ()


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
    A task's ``priority`` (low, normal or high) becomes its importance, its
    ``kind`` (assignment or exam; absent means assignment) its kind, and
    its saved ``prerequisites`` become ``prerequisite_ids`` (see
    :func:`linked_tasks` for links to work due after the window).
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
                kind=TaskKind(task.get("kind", TaskKind.ASSIGNMENT)),
            )
            for task in inputs["tasks"]
        ),
        # Links are added below, once the tasks in scope are known.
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
    links = {task["id"]: task.get("prerequisites", []) for task in inputs["tasks"]}
    tasks, waiting = linked_tasks(included, links, request.window_end)
    # The request above validated the time zone, so the days resolve safely.
    days = logged_by_day(logged, start_date=start_date, timezone=timezone)
    if excluded or days or tasks != request.tasks:
        request = replace(request, tasks=tasks, logged_work=days)
    return IntakeScheduleRequest(request, tuple(excluded), waiting)


def linked_tasks(
    tasks: Sequence[Task], links: Mapping[str, Sequence[str]], window_end: datetime
) -> tuple[tuple[Task, ...], tuple[tuple[str, str], ...]]:
    """Attach saved links to in-scope tasks and hold back work that must wait.

    Links to tasks outside ``tasks`` (due before the window) are dropped.
    Finished tasks (no remaining work) drop out of the links too: they keep
    none, and their dependents come after their prerequisites instead, just
    as when "Clear finished" deletes them. Then:

    * unfinished work due inside the window must finish in it, and so must
      every step before it: those keep their links and the solver orders
      them;
    * work due after the window would otherwise be a soft head start, which
      only an unlinked task can get (``ScheduleRequest.head_start_targets``),
      so one stage at a time moves: a later task with no earlier steps left
      gets its head start, and a later task with an unfinished earlier step
      *waits*. It is left out of this plan and reported with its nearest such
      step, and is planned once that step is done.

    Returns:
        The tasks to plan, in input order, and the waiting (task, step) pairs.
    """
    by_id = {task.id: task for task in tasks}
    graph = {
        task.id: {p for p in links.get(task.id, ()) if p in by_id and p != task.id}
        for task in tasks
    }
    # Stitch finished tasks out: their dependents inherit their prerequisites.
    for task in tasks:
        if not task.required_blocks:
            inherited = graph.pop(task.id)
            for prerequisites in graph.values():
                if task.id in prerequisites:
                    prerequisites.discard(task.id)
                    prerequisites.update(inherited)
    # Unfinished work due in the window, and every step before it.
    required: set[str] = set()
    stack = [t.id for t in tasks if t.id in graph and t.due <= window_end]
    while stack:
        task_id = stack.pop()
        if task_id not in required:
            required.add(task_id)
            stack.extend(graph[task_id])
    waiting = tuple(
        (task.id, min(graph[task.id]))
        for task in tasks
        if task.id in graph and task.id not in required and graph[task.id]
    )
    held = {task_id for task_id, _ in waiting}
    planned = tuple(
        replace(task, prerequisite_ids=tuple(sorted(graph.get(task.id, ()))))
        for task in tasks
        if task.id not in held
    )
    return planned, waiting
