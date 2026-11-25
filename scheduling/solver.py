"""Find a feasible schedule with OR-Tools CP-SAT."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from math import isfinite

from ortools.sat.python import cp_model

from .models import BLOCK, ScheduleRequest, Session
from .validation import Violation, validate_schedule

DEFAULT_TIME_LIMIT_SECONDS = 5.0


class SolveStatus(StrEnum):
    """Outcome of a feasibility search and independent validation."""

    FEASIBLE = "feasible"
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
    request: ScheduleRequest, *, time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS
) -> SolveResult:
    """Find a complete plan for the tasks and fixed commitments in request.

    The limit applies to the CP-SAT search. A zero-second budget is allowed
    and can return an unresolved result immediately.
    """
    if not isfinite(time_limit_seconds) or time_limit_seconds < 0:
        raise ValueError("The time limit must be finite and nonnegative.")

    model = cp_model.CpModel()
    placements: dict[datetime, list[tuple[str, cp_model.IntVar]]] = {
        start: [] for start in _free_block_starts(request)
    }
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
    return SolveResult(SolveStatus.FEASIBLE, solver_status, sessions)


def _free_block_starts(request: ScheduleRequest) -> Iterator[datetime]:
    """Yield whole, future 30-minute blocks clear of fixed commitments."""
    start = request.window_start
    while (end := start + BLOCK) <= request.window_end:
        if start >= request.now and all(
            end <= busy.start or busy.end <= start for busy in request.busy
        ):
            yield start
        start = end
