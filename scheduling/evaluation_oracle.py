"""Independent feasibility oracle for labelling evaluation scenarios.

Benchmark labels must not come from the code under test, so this module
shares no logic with ``solver`` or ``validation``. It reads only the request's
public fields and decides feasibility in one of three sound ways:

* ``max_flow``: without prerequisites, an exact maximum flow over
  source -> task -> slot group -> local day -> sink. Slots in one group share
  a local day and the same set of tasks whose deadline they meet, so they are
  interchangeable. The flow is feasible exactly when it carries every block,
  and its decomposition is a witness schedule.
* ``witness``: with prerequisites, an earliest-deadline-first list schedule
  that this module's own ``check`` accepts proves feasibility.
* ``tightened_flow``: with prerequisites, the flow on deadlines tightened so
  each dependent still fits after its prerequisite is a relaxation; when it
  cannot carry every block the request is infeasible.

``brute_force`` enumerates every assignment of tiny requests and is used in
tests to cross-check the other methods. A request none of these settles is
reported as undetermined, and scenario construction rejects it.
"""

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import product
from zoneinfo import ZoneInfo

from .models import ScheduleRequest, Session

HALF_HOUR = timedelta(minutes=30)
_MINUTES_PER_BLOCK = 30


@dataclass(frozen=True)
class Label:
    """An oracle verdict: feasibility, a witness when feasible, and the method."""

    feasible: bool | None
    witness: tuple[Session, ...] | None
    method: str


def _blocks_needed(minutes: int) -> int:
    """Round minutes up to whole half-hour blocks."""
    return -(-minutes // _MINUTES_PER_BLOCK)


def _local_date(instant: datetime, timezone: str) -> date:
    """Return the local calendar date of an instant."""
    return instant.astimezone(ZoneInfo(timezone)).date()


def _open_slots(request: ScheduleRequest) -> list[datetime]:
    """List half-hour starts that are future, free of busy time and in windows."""
    slots: list[datetime] = []
    cursor = request.window_start
    while cursor + HALF_HOUR <= request.window_end:
        end = cursor + HALF_HOUR
        busy = any(item.start < end and cursor < item.end for item in request.busy)
        inside = request.study_windows is None or any(
            window.start <= cursor and end <= window.end
            for window in request.study_windows
        )
        if cursor >= request.now and not busy and inside:
            slots.append(cursor)
        cursor = end
    return slots


def _day_caps(request: ScheduleRequest) -> dict[date, int] | None:
    """Return remaining whole blocks per local day, or None when unlimited."""
    if request.daily_max_minutes is None:
        return None
    used: dict[date, int] = {}
    for session in request.completed_sessions:
        day = _local_date(session.start, request.timezone)
        minutes = int((session.end - session.start).total_seconds() // 60)
        used[day] = used.get(day, 0) + minutes
    for entry in request.logged_work:
        used[entry.day] = used.get(entry.day, 0) + entry.minutes
    caps: dict[date, int] = {}
    for offset in range(14):
        day = request.start_date + timedelta(days=offset)
        left = max(0, request.daily_max_minutes - used.get(day, 0))
        caps[day] = left // _MINUTES_PER_BLOCK
    return caps


def _horizons(request: ScheduleRequest, slots: Sequence[datetime]) -> dict[str, int]:
    """Count the leading slots each task may use, tightened for dependents.

    A prerequisite must finish before a dependent's first block, and the
    dependent needs its own blocks before its horizon, so the prerequisite's
    horizon is at most the dependent's horizon minus the dependent's blocks.
    Repeating until nothing changes handles chains in any order.
    """
    need = {task.id: _blocks_needed(task.remaining_minutes) for task in request.tasks}
    horizon = {
        task.id: sum(1 for start in slots if start + HALF_HOUR <= task.due)
        for task in request.tasks
    }
    changed = True
    while changed:
        changed = False
        for task in request.tasks:
            if not need[task.id]:
                continue
            for prerequisite in task.prerequisite_ids:
                if not need[prerequisite]:
                    continue
                bound = max(0, horizon[task.id] - need[task.id])
                if bound < horizon[prerequisite]:
                    horizon[prerequisite] = bound
                    changed = True
    return horizon


class _Network:
    """A small Edmonds-Karp maximum flow on an adjacency-list residual graph."""

    def __init__(self, size: int) -> None:
        """Create ``size`` nodes with no arcs."""
        self.arcs: list[list[int]] = [[] for _ in range(size)]
        self.head: list[int] = []
        self.capacity: list[int] = []

    def add(self, tail: int, head: int, capacity: int) -> int:
        """Add an arc and its residual twin; return the forward arc's index."""
        self.arcs[tail].append(len(self.head))
        self.head.append(head)
        self.capacity.append(capacity)
        self.arcs[head].append(len(self.head))
        self.head.append(tail)
        self.capacity.append(0)
        return len(self.head) - 2

    def max_flow(self, source: int, sink: int) -> int:
        """Push flow along shortest augmenting paths until none remain."""
        total = 0
        while True:
            parent: dict[int, int] = {source: -1}
            queue = deque([source])
            while queue and sink not in parent:
                node = queue.popleft()
                for arc in self.arcs[node]:
                    head = self.head[arc]
                    if self.capacity[arc] > 0 and head not in parent:
                        parent[head] = arc
                        queue.append(head)
            if sink not in parent:
                return total
            path: list[int] = []
            node = sink
            while node != source:
                path.append(parent[node])
                node = self.head[parent[node] ^ 1]
            push = min(self.capacity[arc] for arc in path)
            for arc in path:
                self.capacity[arc] -= push
                self.capacity[arc ^ 1] += push
            total += push

    def flow(self, arc: int) -> int:
        """Return the flow on a forward arc (its twin's residual capacity)."""
        return self.capacity[arc ^ 1]


def flow_schedule(
    request: ScheduleRequest, *, tightened: bool
) -> tuple[Session, ...] | None:
    """Return a schedule from a maximum flow, or None if it cannot carry all work.

    Prerequisites are ignored except through tightened horizons, so with
    prerequisites a None result proves infeasibility but a schedule may
    violate ordering.
    """
    slots = _open_slots(request)
    horizon = (
        _horizons(request, slots)
        if tightened
        else {
            task.id: sum(1 for start in slots if start + HALF_HOUR <= task.due)
            for task in request.tasks
        }
    )
    tasks = [
        task for task in request.tasks if _blocks_needed(task.remaining_minutes) > 0
    ]
    caps = _day_caps(request)
    groups: list[tuple[date, int, list[datetime]]] = []
    for index, start in enumerate(slots):
        day = _local_date(start, request.timezone)
        if _local_date(start + HALF_HOUR - timedelta(seconds=1), request.timezone) != (
            day
        ):
            raise ValueError("The oracle needs blocks within one local day.")
        eligible = sum(1 for task in tasks if index < horizon[task.id])
        if groups and groups[-1][0] == day and groups[-1][1] == eligible:
            groups[-1][2].append(start)
        else:
            groups.append((day, eligible, [start]))
    days = sorted({group[0] for group in groups})
    network = _Network(2 + len(tasks) + len(groups) + len(days))
    group_base = 2 + len(tasks)
    day_base = group_base + len(groups)
    arcs: list[tuple[str, int, int]] = []
    for position, task in enumerate(tasks):
        network.add(0, 2 + position, _blocks_needed(task.remaining_minutes))
        first = 0
        for number, (_, _, members) in enumerate(groups):
            last = first + len(members)
            usable = min(last, horizon[task.id]) - first
            if usable > 0:
                arc = network.add(2 + position, group_base + number, usable)
                arcs.append((task.id, number, arc))
            first = last
    for number, (day, _, members) in enumerate(groups):
        network.add(group_base + number, day_base + days.index(day), len(members))
    for position, day in enumerate(days):
        limit = None if caps is None else caps.get(day, 0)
        available = sum(len(group[2]) for group in groups if group[0] == day)
        network.add(day_base + position, 1, available if limit is None else limit)
    required = sum(_blocks_needed(task.remaining_minutes) for task in tasks)
    if network.max_flow(0, 1) < required:
        return None
    taken: dict[int, int] = {}
    sessions: list[Session] = []
    for task_id, number, arc in arcs:
        members = groups[number][2]
        for _ in range(network.flow(arc)):
            start = members[taken.get(number, 0)]
            taken[number] = taken.get(number, 0) + 1
            sessions.append(Session(task_id, start, start + HALF_HOUR))
    return tuple(sorted(sessions, key=lambda session: session.start))


def list_schedule(request: ScheduleRequest) -> tuple[Session, ...]:
    """Place blocks earliest-tightened-deadline-first once prerequisites finish."""
    slots = _open_slots(request)
    horizon = _horizons(request, slots)
    caps = _day_caps(request)
    left = {task.id: _blocks_needed(task.remaining_minutes) for task in request.tasks}
    order = sorted(request.tasks, key=lambda task: (horizon[task.id], task.id))
    used: dict[date, int] = {}
    sessions: list[Session] = []
    for index, start in enumerate(slots):
        day = _local_date(start, request.timezone)
        if caps is not None and used.get(day, 0) >= caps.get(day, 0):
            continue
        for task in order:
            ready = all(not left[p] for p in task.prerequisite_ids)
            if left[task.id] and index < horizon[task.id] and ready:
                left[task.id] -= 1
                used[day] = used.get(day, 0) + 1
                sessions.append(Session(task.id, start, start + HALF_HOUR))
                break
    return tuple(sessions)


def check(request: ScheduleRequest, sessions: Sequence[Session]) -> list[str]:
    """Return every hard-rule problem with a schedule (independent checker)."""
    problems: list[str] = []
    open_slots = set(_open_slots(request))
    tasks = {task.id: task for task in request.tasks}
    seen: set[datetime] = set()
    count: dict[str, int] = {}
    first: dict[str, datetime] = {}
    last: dict[str, datetime] = {}
    per_day: dict[date, int] = {}
    for session in sessions:
        task = tasks.get(session.task_id)
        if task is None:
            problems.append(f"unknown task {session.task_id}")
            continue
        if session.end - session.start != HALF_HOUR or session.start not in open_slots:
            problems.append(f"{session.task_id} uses an unavailable block")
        if session.start in seen:
            problems.append(f"{session.start} is double-booked")
        seen.add(session.start)
        if session.end > task.due:
            problems.append(f"{session.task_id} ends after its deadline")
        count[task.id] = count.get(task.id, 0) + 1
        first[task.id] = min(first.get(task.id, session.start), session.start)
        last[task.id] = max(last.get(task.id, session.end), session.end)
        day = _local_date(session.start, request.timezone)
        per_day[day] = per_day.get(day, 0) + 1
    for task in request.tasks:
        if count.get(task.id, 0) != _blocks_needed(task.remaining_minutes):
            problems.append(f"{task.id} has the wrong number of blocks")
        for prerequisite in task.prerequisite_ids:
            if (
                task.id in first
                and prerequisite in last
                and last[prerequisite] > first[task.id]
            ):
                problems.append(f"{task.id} starts before {prerequisite} ends")
    caps = _day_caps(request)
    if caps is not None:
        problems.extend(
            f"{day} exceeds the daily limit"
            for day, blocks in per_day.items()
            if blocks > caps.get(day, 0)
        )
    return problems


def label(request: ScheduleRequest) -> Label:
    """Decide feasibility soundly, or report it as undetermined."""
    if not any(task.prerequisite_ids for task in request.tasks):
        schedule = flow_schedule(request, tightened=False)
        return Label(schedule is not None, schedule, "max_flow")
    schedule = list_schedule(request)
    if not check(request, schedule):
        return Label(True, schedule, "witness")
    if flow_schedule(request, tightened=True) is None:
        return Label(False, None, "tightened_flow")
    return Label(None, None, "undetermined")


def brute_force(request: ScheduleRequest, *, max_slots: int = 8) -> bool:
    """Try every assignment of open slots to tasks (tiny requests only)."""
    slots = _open_slots(request)
    if len(slots) > max_slots:
        raise ValueError("The request is too large to enumerate.")
    names = [task.id for task in request.tasks]
    for choice in product([None, *names], repeat=len(slots)):
        sessions = [
            Session(task_id, start, start + HALF_HOUR)
            for task_id, start in zip(choice, slots, strict=True)
            if task_id is not None
        ]
        if not check(request, sessions):
            return True
    return False
