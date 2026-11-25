"""Find a feasible schedule with OR-Tools CP-SAT."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from math import isfinite

from ortools.sat.python import cp_model

from .models import BLOCK, SECOND, ScheduleRequest, Session, as_utc
from .validation import Violation, validate_schedule

DEFAULT_TIME_LIMIT_SECONDS = 5.0
_SlotPlacements = dict[datetime, list[tuple[str, cp_model.IntVar]]]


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


def solve_schedule(
    request: ScheduleRequest,
    *,
    time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS,
    preferred_sessions: Sequence[Session] = (),
) -> SolveResult:
    """Find a complete plan and maximize retained future blocks when supplied.

    The limit applies to the CP-SAT search. A zero-second budget is allowed
    and can return an unresolved result immediately. OPTIMAL certifies an
    active retention objective. FEASIBLE certifies the hard constraints.
    """
    if not isfinite(time_limit_seconds) or time_limit_seconds < 0:
        raise ValueError("The time limit must be finite and nonnegative.")

    model, placements = _build_model(request)
    retained = _retention_variables(placements, preferred_sessions, request.now)
    if retained:
        model.maximize(cp_model.LinearExpr.sum(retained))
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    solver.parameters.max_time_in_seconds = time_limit_seconds
    code = solver.solve(model)
    solver_status = solver.status_name(code)
    if code == cp_model.INFEASIBLE:
        return SolveResult(SolveStatus.INFEASIBLE, solver_status)
    if code == cp_model.UNKNOWN:
        return SolveResult(SolveStatus.UNRESOLVED, solver_status)
    if code not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return SolveResult(SolveStatus.SOLVER_ERROR, solver_status)

    sessions = tuple(
        Session(task_id, start, start + BLOCK)
        for start, candidates in placements.items()
        for task_id, selected in candidates
        if solver.boolean_value(selected)
    )
    violations = validate_schedule(request, sessions)
    if violations:
        return SolveResult(
            SolveStatus.INVALID_PLAN, solver_status, violations=violations
        )
    status = (
        SolveStatus.OPTIMAL
        if retained and code == cp_model.OPTIMAL
        else SolveStatus.FEASIBLE
    )
    return SolveResult(status, solver_status, sessions)


def _retention_variables(
    placements: _SlotPlacements, previous: Sequence[Session], now: datetime
) -> list[cp_model.IntVar]:
    """Match previous future blocks by task ID and UTC start."""
    if not previous:
        return []
    future: set[tuple[str, datetime]] = set()
    for session in previous:
        start, end = as_utc(session.start), as_utc(session.end)
        if end - start != BLOCK:
            raise ValueError("A previous session must be a 30-minute block.")
        if start >= now:
            future.add((session.task_id, start))
    return [
        selected
        for start, candidates in placements.items()
        for task_id, selected in candidates
        if (task_id, start) in future
    ]


def _build_model(request: ScheduleRequest) -> tuple[cp_model.CpModel, _SlotPlacements]:
    """Encode task effort, prerequisites, exclusivity and daily capacity."""
    model = cp_model.CpModel()
    placements: _SlotPlacements = {start: [] for start in _free_block_starts(request)}
    for task in sorted(request.tasks, key=lambda task: (task.due, task.id)):
        required_blocks = task.required_blocks
        if required_blocks == 0:
            continue
        choices = []
        for start, candidates in placements.items():
            if start + BLOCK > task.due:
                break
            selected = model.new_bool_var(f"{task.id}@{start.isoformat()}")
            choices.append(selected)
            candidates.append((task.id, selected))
        if required_blocks > len(choices):
            # Encode the contradiction without passing a possibly oversized count.
            model.add(False)
            break
        model.add(cp_model.LinearExpr.sum(choices) == required_blocks)
    for candidates in placements.values():
        if len(candidates) > 1:
            model.add_at_most_one(selected for _, selected in candidates)
    _add_prerequisites(model, request, placements)
    _add_daily_limits(model, request, placements)
    return model, placements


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


def _add_daily_limits(
    model: cp_model.CpModel,
    request: ScheduleRequest,
    placements: _SlotPlacements,
) -> None:
    """Constrain future work to remaining capacity on each local day."""
    for _, day_start, day_end, limit_seconds in request.daily_capacity():
        variables: list[cp_model.IntVar] = []
        weights: list[int] = []
        for start, candidates in placements.items():
            seconds = (min(day_end, start + BLOCK) - max(day_start, start)) // SECOND
            if seconds > 0:
                variables.extend(selected for _, selected in candidates)
                weights.extend([seconds] * len(candidates))
        if sum(weights) > limit_seconds:
            model.add(
                cp_model.LinearExpr.weighted_sum(variables, weights) <= limit_seconds
            )


def _add_prerequisites(
    model: cp_model.CpModel, request: ScheduleRequest, placements: _SlotPlacements
) -> None:
    """Require every prerequisite's chosen blocks to precede dependent blocks."""
    prerequisites = {
        task.id: task.prerequisite_ids
        for task in request.tasks
        if task.prerequisite_ids
    }
    if not prerequisites:
        return
    prerequisite_ids = {task_id for ids in prerequisites.values() for task_id in ids}
    finishes = {
        task_id: model.new_int_var(0, len(placements), f"finish:{task_id}")
        for task_id in sorted(prerequisite_ids)
    }
    # A finish cutoff is bounded below by the end of each chosen prerequisite
    # block and bounded above by the start of each chosen dependent block.
    for index, candidates in enumerate(placements.values()):
        for task_id, selected in candidates:
            if task_id in finishes:
                model.add(finishes[task_id] >= index + 1).only_enforce_if(selected)
            for prerequisite_id in prerequisites.get(task_id, ()):
                model.add(finishes[prerequisite_id] <= index).only_enforce_if(selected)
