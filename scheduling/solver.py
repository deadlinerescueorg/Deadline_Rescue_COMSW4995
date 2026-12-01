"""Find a feasible, sensible study schedule.

The model has one Boolean per (task, free 30-minute block) pair. Hard
constraints: each task gets exactly its required blocks before its deadline,
each block holds at most one task, prerequisite work precedes dependent work,
and each local day stays within its remaining daily budget.

The objective is lexicographic. Retaining previous future blocks (replans)
always dominates; below that a soft quality cost avoids local night hours,
prefers earlier days and spreads heavy days. The quality cost never changes
which schedules are valid, only which valid schedule is returned.

Two exact tools keep realistic workloads fast:

* A min-cost flow (source -> task -> block -> local day -> sink) solves the
  whole model exactly when there are no prerequisites: its maximum flow
  decides feasibility and its minimum cost is the optimal objective. With
  prerequisites it is still a valid relaxation (deadlines are tightened so
  that dependents keep room), so a short flow proves infeasibility.
* Otherwise CP-SAT solves the model. Prerequisites use monotone Boolean prefix
  chains, and an earliest-deadline-first assignment on the tightened deadlines
  seeds a complete solution hint.

Every returned schedule is checked by the independent validator first.
"""

from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from graphlib import TopologicalSorter
from math import isfinite
from zoneinfo import ZoneInfo

from ortools.graph.python import min_cost_flow
from ortools.sat.python import cp_model

from .models import BLOCK, SECOND, ScheduleRequest, Session, normalize_future_sessions
from .validation import Violation, validate_schedule

DEFAULT_TIME_LIMIT_SECONDS = 5.0
# CP-SAT workers for wall-clock solves; deterministic budgets use one worker.
PARALLEL_WORKERS = 8
# Local wall-clock hours the quality objective avoids: [23:00, 07:00).
NIGHT_START_HOUR = 23
NIGHT_END_HOUR = 7
# Blocks per local day above which the quality objective prefers other days.
SOFT_DAILY_BLOCKS = 8
_BLOCK_SECONDS = int(BLOCK.total_seconds())
# Waiting costs one unit per hour after the window start, at most 14 * 24.
_HOUR = 2 * BLOCK
# Any daytime block anywhere in the window costs less than one night block.
_NIGHT_COST = 14 * 24
# One block over the soft daily load costs about as much as waiting 3 days.
_OVERLOAD_COST = 3 * 24
_FLOW_STATUS = "OPTIMAL"

Assignment = dict[str, set[int]]


class SolveStatus(StrEnum):
    """Outcome of a feasibility search and independent validation."""

    FEASIBLE = "feasible"
    OPTIMAL = "optimal"
    INFEASIBLE = "infeasible"
    UNRESOLVED = "unresolved"
    SOLVER_ERROR = "solver_error"
    INVALID_PLAN = "invalid_plan"


@dataclass(frozen=True)
class SolveResult:
    """Only independently validated schedules carry work sessions."""

    status: SolveStatus
    solver_status: str
    sessions: tuple[Session, ...] = ()
    violations: tuple[Violation, ...] = ()


@dataclass(frozen=True)
class _Slots:
    """Free block starts in chronological order and their per-slot facts.

    ``days[i]`` is the offset of the local day containing slot ``i``, or -1
    when the block straddles a local midnight. ``day_caps`` holds the
    remaining whole blocks of each capped day. ``limits`` maps each task with
    work to the number of leading slots it may use: those ending by its
    deadline, tightened so every dependent task still fits afterwards.
    """

    starts: tuple[datetime, ...]
    costs: tuple[int, ...]
    night: tuple[bool, ...]
    days: tuple[int, ...]
    day_caps: Mapping[int, int]
    day_count: int
    limits: Mapping[str, int]


def is_night(start: datetime, timezone: str) -> bool:
    """Report whether a block starts in local night hours (23:00 to 07:00)."""
    hour = start.astimezone(ZoneInfo(timezone)).hour
    return hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR


def solve_schedule(
    request: ScheduleRequest,
    *,
    time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS,
    preferred_sessions: Sequence[Session] = (),
    deterministic_time_limit: float | None = None,
) -> SolveResult:
    """Find a complete plan, maximizing retained future blocks when supplied.

    When the exact flow or its prerequisite-respecting relabelling already
    reaches the flow lower bound, no search is needed and the limits do not
    apply. Otherwise ``time_limit_seconds`` is a wall-clock cap on CP-SAT
    including its presolve; building the model and the hint happen before
    that clock starts. ``deterministic_time_limit`` also caps CP-SAT's
    deterministic work units so results near the limit are reproducible
    across machines. A zero-second budget can return an unresolved result
    immediately. OPTIMAL certifies the best attainable retention score;
    FEASIBLE certifies the hard constraints; INFEASIBLE is a proof from CP-SAT
    or from the flow bound.
    """
    for limit in (time_limit_seconds, deterministic_time_limit):
        if limit is not None and (not isfinite(limit) or limit < 0):
            raise ValueError("The time limit must be finite and nonnegative.")

    slots = _slots(request)
    tasks = [task for task in request.tasks if task.required_blocks]
    if any(task.required_blocks > slots.limits[task.id] for task in tasks):
        return SolveResult(SolveStatus.INFEASIBLE, "INFEASIBLE")
    objective = _Objective.build(request, slots, preferred_sessions)
    hint: Assignment | None = None
    bound: int | None = None
    if -1 not in slots.days:
        relaxed = _flow_assignment(request, slots, objective)
        if relaxed is None:
            return SolveResult(SolveStatus.INFEASIBLE, "INFEASIBLE")
        hint, bound = relaxed
        if any(task.prerequisite_ids for task in tasks):
            hint = _best_hint(
                request,
                objective,
                (_relabel(request, slots, hint), _repair(request, objective)),
            )
        if hint is not None and objective.value(hint) == bound:
            status = (
                SolveStatus.OPTIMAL if objective.retaining else SolveStatus.FEASIBLE
            )
            return _validated(request, slots, hint, status, _FLOW_STATUS)
    return _solve_cp_sat(
        request,
        objective,
        hint
        or _best_hint(request, objective, (_greedy_assignment(request, slots),))
        or {},
        bound=bound,
        limits=(time_limit_seconds, deterministic_time_limit),
    )


class _StopAtBound(cp_model.CpSolverSolutionCallback):
    """Stop CP-SAT once a solution's retention is certified optimal.

    Any schedule retaining one more block scores at least ``slack + 1`` lower
    than the current one (see ``_Objective``), so a solution within ``slack``
    of a valid lower bound (the flow relaxation's cost or CP-SAT's own bound)
    has the best attainable retention. Quality is then good enough: it comes
    from the hint or from CP-SAT's improvements so far.
    """

    def __init__(self, bound: int | None, slack: int) -> None:
        """Remember the relaxation bound, if any, and the quality slack."""
        super().__init__()
        self.bound = bound
        self.slack = slack
        self.settled = False

    def on_solution_callback(self) -> None:
        """Stop the search when retention is certified optimal."""
        bound = self.best_objective_bound
        if self.bound is not None:
            bound = max(bound, self.bound)
        if self.objective_value - bound <= self.slack:
            self.settled = True
            self.stop_search()


def _solve_cp_sat(
    request: ScheduleRequest,
    objective: "_Objective",
    hint: Assignment,
    *,
    bound: int | None,
    limits: tuple[float, float | None],
) -> SolveResult:
    """Run CP-SAT from a hint and map its status.

    Presolve is off: the encoding is already tight (tightened horizons and
    prefix chains), and on large models presolve alone could use the whole
    budget before the hint is even loaded. With a deterministic budget the
    search uses one worker so results are reproducible; otherwise it uses
    ``PARALLEL_WORKERS`` (including large-neighbourhood search) under the
    wall-clock cap.
    """
    slots = objective.slots
    encoding = _encode(request, slots, objective)
    encoding.add_hint(hint)
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1 if limits[1] is not None else PARALLEL_WORKERS
    solver.parameters.cp_model_presolve = False
    solver.parameters.cp_model_probing_level = 0
    solver.parameters.max_time_in_seconds = limits[0]
    if limits[1] is not None:
        solver.parameters.max_deterministic_time = limits[1]
    stopper = _StopAtBound(bound, objective.max_quality)
    code = solver.solve(encoding.model, stopper)
    solver_status = solver.status_name(code)
    if code == cp_model.INFEASIBLE:
        return SolveResult(SolveStatus.INFEASIBLE, solver_status)
    if code == cp_model.UNKNOWN:
        return SolveResult(SolveStatus.UNRESOLVED, solver_status)
    if code not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return SolveResult(SolveStatus.SOLVER_ERROR, solver_status)
    assignment = {
        task_id: {
            index for index, chosen in enumerate(row) if solver.boolean_value(chosen)
        }
        for task_id, row in encoding.choices.items()
    }
    proven = code == cp_model.OPTIMAL or stopper.settled
    status = (
        SolveStatus.OPTIMAL if objective.retaining and proven else SolveStatus.FEASIBLE
    )
    return _validated(request, slots, assignment, status, solver_status)


def _validated(
    request: ScheduleRequest,
    slots: _Slots,
    assignment: Assignment,
    status: SolveStatus,
    solver_status: str,
) -> SolveResult:
    """Turn a slot assignment into sessions and release it only if it validates."""
    sessions = tuple(
        sorted(
            (
                Session(task_id, slots.starts[index], slots.starts[index] + BLOCK)
                for task_id, indexes in assignment.items()
                for index in indexes
            ),
            key=lambda session: (session.start, session.task_id),
        )
    )
    violations = validate_schedule(request, sessions)
    if violations:
        return SolveResult(
            SolveStatus.INVALID_PLAN, solver_status, violations=violations
        )
    return SolveResult(status, solver_status, sessions)


def _free_block_starts(request: ScheduleRequest) -> Iterator[datetime]:
    """Yield whole blocks inside study windows and clear of fixed commitments."""
    windows = request.study_windows
    start = request.window_start
    while (end := start + BLOCK) <= request.window_end:
        if (
            start >= request.now
            and all(end <= busy.start or busy.end <= start for busy in request.busy)
            and (
                windows is None
                or any(
                    window.start <= start and end <= window.end for window in windows
                )
            )
        ):
            yield start
        start = end


def _slots(request: ScheduleRequest) -> _Slots:
    """Collect free blocks, their soft costs, local days and task horizons."""
    starts = tuple(_free_block_starts(request))
    zone = ZoneInfo(request.timezone)
    days = [(start, end) for _, start, end in request.local_days()]
    night: list[bool] = []
    costs: list[int] = []
    day_index: list[int] = []
    for start in starts:
        hour = start.astimezone(zone).hour
        dark = hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR
        night.append(dark)
        costs.append((start - request.window_start) // _HOUR + dark * _NIGHT_COST)
        day_index.append(
            next(
                (
                    offset
                    for offset, (day_start, day_end) in enumerate(days)
                    if day_start <= start and start + BLOCK <= day_end
                ),
                -1,
            )
        )
    offsets = {day_start: offset for offset, (day_start, _) in enumerate(days)}
    day_caps = {
        offsets[day_start]: seconds // _BLOCK_SECONDS
        for _, day_start, _, seconds in request.daily_capacity()
    }
    ends = [start + BLOCK for start in starts]
    deadline_limits = {
        task.id: bisect_right(ends, task.due)
        for task in request.tasks
        if task.required_blocks
    }
    return _Slots(
        starts,
        tuple(costs),
        tuple(night),
        tuple(day_index),
        day_caps,
        len(days),
        _tightened_limits(request, deadline_limits),
    )


def _tightened_limits(
    request: ScheduleRequest, limits: Mapping[str, int]
) -> dict[str, int]:
    """Shrink each prerequisite's horizon so its dependents still fit afterwards.

    All of a dependent D's blocks follow all of its prerequisite P's blocks and
    lie in D's first ``limit(D)`` slots, so P must finish within the first
    ``limit(D) - blocks(D)`` slots. Dependents are processed before their
    prerequisites, so tightening propagates along chains. Only tasks with
    remaining work constrain each other, as in the validator.
    """
    tightened = dict(limits)
    graph = {
        task.id: tuple(p for p in task.prerequisite_ids if p in limits)
        for task in request.tasks
        if task.id in limits
    }
    blocks = {task.id: task.required_blocks for task in request.tasks}
    order = list(TopologicalSorter(graph).static_order())
    for task_id in reversed(order):
        for prerequisite_id in graph.get(task_id, ()):
            room = max(0, tightened[task_id] - blocks[task_id])
            tightened[prerequisite_id] = min(tightened[prerequisite_id], room)
    return tightened


@dataclass(frozen=True)
class _Objective:
    """The lexicographic objective shared by the flow, the hints and CP-SAT.

    Minimize ``quality - weight * retained``. ``quality`` is at most
    ``max_quality`` and ``weight = 2 * max_quality + 1``, so one more retained
    block always outweighs any quality difference, and a solution within
    ``max_quality`` of a lower bound has the best attainable retention.
    """

    slots: _Slots
    preferred: frozenset[tuple[str, datetime]]
    weight: int
    max_quality: int
    retaining: bool

    @classmethod
    def build(
        cls, request: ScheduleRequest, slots: _Slots, previous: Sequence[Session]
    ) -> "_Objective":
        """Match previous future blocks by task and UTC start and size the weight."""
        preferred = frozenset(
            (session.task_id, session.start)
            for session in normalize_future_sessions(previous, request.now)
        )
        index_of = {start: index for index, start in enumerate(slots.starts)}
        retaining = any(
            index_of.get(start, len(slots.starts)) < slots.limits.get(task_id, 0)
            for task_id, start in preferred
        )
        blocks = sum(task.required_blocks for task in request.tasks)
        max_quality = blocks * (max(slots.costs, default=0) + _OVERLOAD_COST)
        return cls(slots, preferred, 2 * max_quality + 1, max_quality, retaining)

    def retained(self, task_id: str, index: int) -> bool:
        """Report whether placing the task in this slot keeps a previous block."""
        return (task_id, self.slots.starts[index]) in self.preferred

    def arc_cost(self, task_id: str, index: int) -> int:
        """Return the per-block cost of placing a task in a slot."""
        bonus = self.weight if self.retained(task_id, index) else 0
        return self.slots.costs[index] - bonus

    def value(self, assignment: Assignment) -> int:
        """Evaluate an assignment exactly as the flow and CP-SAT do."""
        slots = self.slots
        total = 0
        load: dict[int, int] = {}
        for task_id, indexes in assignment.items():
            for index in indexes:
                total += self.arc_cost(task_id, index)
                load[slots.days[index]] = load.get(slots.days[index], 0) + 1
        return total + _OVERLOAD_COST * sum(
            max(0, count - SOFT_DAILY_BLOCKS)
            for day, count in load.items()
            if day >= 0 and slots.days.count(day) > SOFT_DAILY_BLOCKS
        )


def _flow_assignment(
    request: ScheduleRequest, slots: _Slots, objective: _Objective
) -> tuple[Assignment, int] | None:
    """Solve the prerequisite-free relaxation as a min-cost flow.

    Returns None when the maximum flow cannot carry every required block,
    which proves the request infeasible. Otherwise returns the assignment and
    its cost, a lower bound on the full objective. Without prerequisites the
    assignment is optimal. Requires every slot to lie within one local day.
    """
    tasks = [task for task in request.tasks if task.required_blocks]
    flow = min_cost_flow.SimpleMinCostFlow()
    source, sink = 0, 1
    slot_base = 2 + len(tasks)
    day_base = slot_base + len(slots.starts)
    arcs: list[tuple[str, int, int]] = []
    for offset, task in enumerate(tasks):
        flow.add_arc_with_capacity_and_unit_cost(
            source, 2 + offset, task.required_blocks, 0
        )
        for index in range(slots.limits[task.id]):
            arc = flow.add_arc_with_capacity_and_unit_cost(
                2 + offset, slot_base + index, 1, objective.arc_cost(task.id, index)
            )
            arcs.append((task.id, index, int(arc)))
    for index, day in enumerate(slots.days):
        flow.add_arc_with_capacity_and_unit_cost(
            slot_base + index, day_base + day, 1, 0
        )
    for day in range(slots.day_count):
        available = slots.days.count(day)
        cap = min(available, slots.day_caps.get(day, available))
        soft = min(cap, SOFT_DAILY_BLOCKS)
        flow.add_arc_with_capacity_and_unit_cost(day_base + day, sink, soft, 0)
        if cap > soft:
            flow.add_arc_with_capacity_and_unit_cost(
                day_base + day, sink, cap - soft, _OVERLOAD_COST
            )
    total = sum(task.required_blocks for task in tasks)
    flow.set_node_supply(source, total)
    flow.set_node_supply(sink, -total)
    flow.solve_max_flow_with_min_cost()
    if int(flow.maximum_flow()) < total:
        return None
    assignment: Assignment = {}
    for task_id, index, arc in arcs:
        if int(flow.flow(arc)):
            assignment.setdefault(task_id, set()).add(index)
    return assignment, int(flow.optimal_cost())


def _relabel(
    request: ScheduleRequest, slots: _Slots, relaxed: Assignment
) -> Assignment | None:
    """Reassign tasks within the relaxation's slots so prerequisites come first.

    Quality depends only on which slots are used, so a relabelling that keeps
    every horizon and prerequisite has the relaxation's quality. Each slot, in
    time order, keeps its relaxed task when that task is ready (all
    prerequisites placed), which preserves retained blocks; otherwise it goes
    to the ready task with the earliest tightened horizon. Returns None when
    some slot cannot be used.
    """
    order = sorted(
        (task for task in request.tasks if task.required_blocks),
        key=lambda task: (slots.limits[task.id], task.due, task.id),
    )
    owner = {
        index: task_id for task_id, indexes in relaxed.items() for index in indexes
    }
    remaining = {task.id: task.required_blocks for task in order}
    assignment: Assignment = {}
    for index in sorted(owner):
        ready = [
            task
            for task in order
            if remaining[task.id]
            and index < slots.limits[task.id]
            and all(not remaining.get(p, 0) for p in task.prerequisite_ids)
        ]
        if not ready:
            return None
        task = next((item for item in ready if item.id == owner[index]), ready[0])
        remaining[task.id] -= 1
        assignment.setdefault(task.id, set()).add(index)
    return assignment


def _best_hint(
    request: ScheduleRequest,
    objective: _Objective,
    candidates: Sequence[Assignment | None],
) -> Assignment | None:
    """Pick the cheapest complete candidate; fall back to any partial one."""
    required = {task.id: task.required_blocks for task in request.tasks}
    complete = [
        candidate
        for candidate in candidates
        if candidate is not None
        and all(len(candidate.get(task_id, ())) == n for task_id, n in required.items())
    ]
    if complete:
        return min(complete, key=objective.value)
    return next((candidate for candidate in candidates if candidate), None)


def _repair(request: ScheduleRequest, objective: _Objective) -> Assignment | None:
    """Keep every still-usable previous block, then refill displaced work.

    Previous blocks stay when their slot is free, within the task's horizon,
    the day's cap and the task's remaining blocks, and after every
    prerequisite's kept blocks. Missing blocks then go, prerequisites first,
    to the cheapest free slots after the task's prerequisites; a dependent's
    kept blocks that a refilled prerequisite now overtakes are refilled in
    turn. Returns None when some work cannot be refilled.
    """
    slots = objective.slots
    if not objective.retaining:
        return None
    tasks = {task.id: task for task in request.tasks if task.required_blocks}
    graph = {
        task_id: tuple(p for p in task.prerequisite_ids if p in tasks)
        for task_id, task in tasks.items()
    }
    order = list(TopologicalSorter(graph).static_order())
    dependents: dict[str, list[str]] = {task_id: [] for task_id in tasks}
    for task_id, prerequisites in graph.items():
        for prerequisite_id in prerequisites:
            dependents[prerequisite_id].append(task_id)
    load: dict[int, int] = {}
    kept: Assignment = {task_id: set() for task_id in tasks}
    for task_id in order:
        after = max((max(kept[p], default=-1) for p in graph[task_id]), default=-1)
        for index in range(after + 1, slots.limits[task_id]):
            day = slots.days[index]
            if (
                len(kept[task_id]) < tasks[task_id].required_blocks
                and objective.retained(task_id, index)
                and load.get(day, 0) < slots.day_caps.get(day, len(slots.starts))
            ):
                kept[task_id].add(index)
                load[day] = load.get(day, 0) + 1
    used = set().union(*kept.values())
    for task_id in order:
        low = max((max(kept[p], default=-1) for p in graph[task_id]), default=-1)
        for index in [index for index in kept[task_id] if index <= low]:
            # A refilled prerequisite now ends later; refill these blocks too.
            kept[task_id].discard(index)
            used.discard(index)
            load[slots.days[index]] -= 1
        missing = tasks[task_id].required_blocks - len(kept[task_id])
        free = sorted(
            (
                index
                for index in range(low + 1, slots.limits[task_id])
                if index not in used
            ),
            key=lambda index: (slots.costs[index], index),
        )
        for index in free:
            day = slots.days[index]
            if missing and load.get(day, 0) < slots.day_caps.get(
                day, len(slots.starts)
            ):
                kept[task_id].add(index)
                used.add(index)
                load[day] = load.get(day, 0) + 1
                missing -= 1
        if missing:
            return None
    return kept


def _greedy_assignment(request: ScheduleRequest, slots: _Slots) -> Assignment:
    """Assign blocks earliest-(tightened)-deadline-first as a CP-SAT hint.

    The first attempt uses daytime slots only; if it cannot place every block
    the second uses all slots. A task may take a slot before its horizon,
    within the day's remaining cap, once every prerequisite is fully placed
    earlier. The result may be partial; CP-SAT repairs or completes it.
    """
    order = sorted(
        (task for task in request.tasks if task.required_blocks),
        key=lambda task: (slots.limits[task.id], task.due, task.id),
    )
    assignment: Assignment = {}
    for allow_night in (False, True):
        remaining = {task.id: task.required_blocks for task in order}
        last = dict.fromkeys(remaining, -1)
        load: dict[int, int] = {}
        assignment = {}
        for index in range(len(slots.starts)):
            day = slots.days[index]
            if (slots.night[index] and not allow_night) or load.get(
                day, 0
            ) >= slots.day_caps.get(day, len(slots.starts)):
                continue
            for task in order:
                ready = all(
                    remaining.get(prerequisite, 0) == 0
                    and last.get(prerequisite, -1) < index
                    for prerequisite in task.prerequisite_ids
                )
                if remaining[task.id] and index < slots.limits[task.id] and ready:
                    remaining[task.id] -= 1
                    last[task.id] = index
                    assignment.setdefault(task.id, set()).add(index)
                    load[day] = load.get(day, 0) + 1
                    break
        if not any(remaining.values()):
            break
    return assignment


@dataclass
class _Encoding:
    """The CP-SAT model and the variables needed to hint and decode it.

    ``choices[task][i]`` selects slot ``i`` for the task; each row covers the
    slots within the task's horizon. ``overloads`` measure blocks above the
    soft daily load and ``chains`` hold prerequisite prefix chains.
    """

    model: cp_model.CpModel
    slots: _Slots
    choices: dict[str, list[cp_model.IntVar]]
    overloads: dict[int, cp_model.IntVar] = field(default_factory=dict)
    chains: dict[str, list[cp_model.IntVar]] = field(default_factory=dict)

    def add_hint(self, hint: Assignment) -> None:
        """Hint every variable, including auxiliaries, from a slot assignment."""
        load: dict[int, int] = {}
        for task_id, row in self.choices.items():
            chosen = hint.get(task_id, set())
            for index, selected in enumerate(row):
                self.model.add_hint(selected, index in chosen)
            for index in chosen:
                day = self.slots.days[index]
                load[day] = load.get(day, 0) + 1
        for day, overload in self.overloads.items():
            self.model.add_hint(overload, max(0, load.get(day, 0) - SOFT_DAILY_BLOCKS))
        for task_id, active in self.chains.items():
            last = max(hint.get(task_id, set()), default=-1)
            for index, variable in enumerate(active):
                self.model.add_hint(variable, index <= last)


def _encode(
    request: ScheduleRequest, slots: _Slots, objective: _Objective
) -> _Encoding:
    """Build hard constraints and the lexicographic retention/quality objective."""
    model = cp_model.CpModel()
    tasks = [task for task in request.tasks if task.required_blocks]
    encoding = _Encoding(
        model,
        slots,
        {
            task.id: [
                model.new_bool_var(f"{task.id}@{index}")
                for index in range(slots.limits[task.id])
            ]
            for task in tasks
        },
    )
    for task in tasks:
        model.add(
            cp_model.LinearExpr.sum(encoding.choices[task.id]) == task.required_blocks
        )
    for index in range(len(slots.starts)):
        in_slot = [row[index] for row in encoding.choices.values() if index < len(row)]
        if len(in_slot) > 1:
            model.add_at_most_one(in_slot)
    _add_prerequisites(encoding, request)
    _add_daily_limits(encoding, request)
    retained = [
        selected
        for task_id, row in encoding.choices.items()
        for index, selected in enumerate(row)
        if objective.retained(task_id, index)
    ]
    model.minimize(
        _quality(encoding) - objective.weight * cp_model.LinearExpr.sum(retained)
    )
    return encoding


def _quality(encoding: _Encoding) -> cp_model.LinearExpr:
    """Build the soft cost: waiting, night blocks and heavy local days."""
    slots = encoding.slots
    terms: list[cp_model.LinearExprT] = []
    per_day: dict[int, list[cp_model.IntVar]] = {}
    for row in encoding.choices.values():
        for index, selected in enumerate(row):
            terms.append(slots.costs[index] * selected)
            per_day.setdefault(slots.days[index], []).append(selected)
    for day, chosen in per_day.items():
        available = slots.days.count(day)
        if day < 0 or available <= SOFT_DAILY_BLOCKS:
            continue
        overload = encoding.model.new_int_var(0, available, f"overload:{day}")
        encoding.model.add(
            overload >= cp_model.LinearExpr.sum(chosen) - SOFT_DAILY_BLOCKS
        )
        encoding.overloads[day] = overload
        terms.append(_OVERLOAD_COST * overload)
    return cp_model.LinearExpr.sum(terms)


def _add_daily_limits(encoding: _Encoding, request: ScheduleRequest) -> None:
    """Constrain future work to remaining capacity on each local day."""
    for _, day_start, day_end, limit_seconds in request.daily_capacity():
        variables: list[cp_model.IntVar] = []
        weights: list[int] = []
        for row in encoding.choices.values():
            for index, selected in enumerate(row):
                start = encoding.slots.starts[index]
                seconds = (
                    min(day_end, start + BLOCK) - max(day_start, start)
                ) // SECOND
                if seconds > 0:
                    variables.append(selected)
                    weights.append(seconds)
        if sum(weights) > limit_seconds:
            encoding.model.add(
                cp_model.LinearExpr.weighted_sum(variables, weights) <= limit_seconds
            )


def _add_prerequisites(encoding: _Encoding, request: ScheduleRequest) -> None:
    """Require every prerequisite's chosen blocks to precede dependent blocks.

    For prerequisite P, ``active[i]`` means "P still has a block at slot i or
    later". The chain is monotone (active[i] implies active[i - 1]), every P
    block at slot i forces active[i], and a dependent block at slot i forbids
    active[i]. Slots past P's horizon need no constraint: P cannot use them.
    """
    model = encoding.model
    for task in request.tasks:
        dependent = encoding.choices.get(task.id)
        if not dependent:
            continue
        for prerequisite_id in task.prerequisite_ids:
            blocks = encoding.choices.get(prerequisite_id)
            if not blocks:
                continue
            if prerequisite_id not in encoding.chains:
                active = [
                    model.new_bool_var(f"active:{prerequisite_id}@{index}")
                    for index in range(len(blocks))
                ]
                for index, selected in enumerate(blocks):
                    model.add_implication(selected, active[index])
                    if index:
                        model.add_implication(active[index], active[index - 1])
                encoding.chains[prerequisite_id] = active
            active = encoding.chains[prerequisite_id]
            for index, selected in enumerate(dependent[: len(active)]):
                model.add_implication(selected, ~active[index])
