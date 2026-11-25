"""Feasibility tests for the OR-Tools scheduling entry point."""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from ortools.sat.python import cp_model

from scheduling.models import BusyInterval, ScheduleRequest, Session, Task
from scheduling.solver import SolveStatus, solve_schedule
from scheduling.validation import Violation, ViolationCode, validate_schedule


def instant(hour: int, minute: int = 0) -> datetime:
    """Build a UTC instant on the fixture day."""
    return datetime(2026, 11, 25, hour, minute, tzinfo=UTC)


class SolverTests(unittest.TestCase):
    """Exercise exact-fill, infeasible, and unresolved schedule requests."""

    def setUp(self) -> None:
        """Set up three study blocks available before the final deadline."""
        self.request = ScheduleRequest(
            start_date=date(2026, 11, 25),
            timezone="America/New_York",
            now=instant(14),
            tasks=(Task("lab", instant(15, 30), 31), Task("essay", instant(16), 30)),
            busy=(
                BusyInterval(instant(14, 45), instant(14, 55)),
                BusyInterval(instant(14, 30), instant(15)),
            ),
        )

    def test_solves_multiple_tasks_at_exact_capacity(self) -> None:
        """Assign each task enough whole blocks without conflict."""
        result = solve_schedule(self.request)
        self.assertEqual(result.status, SolveStatus.FEASIBLE)
        self.assertEqual(
            result.sessions,
            (
                Session("lab", instant(14), instant(14, 30)),
                Session("lab", instant(15), instant(15, 30)),
                Session("essay", instant(15, 30), instant(16)),
            ),
        )
        self.assertEqual(validate_schedule(self.request, result.sessions), ())
        self.assertEqual(solve_schedule(self.request), result)

    def test_infeasible_when_tasks_compete_for_the_same_blocks(self) -> None:
        """Reject a workload that fits each task individually and exceeds capacity."""
        request = replace(
            self.request,
            tasks=(Task("lab", instant(16), 60), Task("essay", instant(16), 60)),
        )
        result = solve_schedule(request)
        self.assertEqual(result.status, SolveStatus.INFEASIBLE)
        self.assertEqual(result.solver_status, "INFEASIBLE")
        self.assertEqual(result.sessions, ())

    def test_infeasible_when_effort_exceeds_the_solver_integer_range(self) -> None:
        """An impossible block count can be rejected without encoding it."""
        request = replace(self.request, tasks=(Task("lab", instant(16), 10**25),))
        result = solve_schedule(request)
        self.assertEqual(result.status, SolveStatus.INFEASIBLE)
        self.assertEqual(result.sessions, ())

    def test_ignores_partially_usable_blocks(self) -> None:
        """Exclude work already started, partially busy, and past a cutoff."""
        request = replace(
            self.request,
            now=instant(14, 1),
            busy=(BusyInterval(instant(14, 59), instant(15, 1)),),
            tasks=(Task("lab", instant(15, 59), 30),),
        )
        self.assertEqual(solve_schedule(request).status, SolveStatus.INFEASIBLE)

    def test_excludes_blocks_beyond_the_window(self) -> None:
        """Keep the last slot inside the window and exclude the next slot."""
        last_start = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)
        end = datetime(2026, 12, 9, 5, tzinfo=UTC)
        request = replace(self.request, now=last_start, tasks=(Task("lab", end, 30),))
        self.assertEqual(
            solve_schedule(request).sessions, (Session("lab", last_start, end),)
        )
        later_due = Task("lab", end + timedelta(minutes=30), 30)
        beyond_window = replace(request, now=end, tasks=(later_due,))
        self.assertEqual(solve_schedule(beyond_window).status, SolveStatus.INFEASIBLE)

    def test_zero_remaining_work_has_an_empty_feasible_schedule(self) -> None:
        """An already complete task does not occupy a block."""
        for tasks in ((), (Task("lab", instant(14), 0),)):
            with self.subTest(tasks=tasks):
                result = solve_schedule(replace(self.request, tasks=tasks))
                self.assertEqual(result.status, SolveStatus.FEASIBLE)
                self.assertEqual(result.sessions, ())

    def test_zero_time_limit_is_unresolved(self) -> None:
        """Exhausting the time budget does not constitute proof of infeasibility."""
        result = solve_schedule(self.request, time_limit_seconds=0)
        self.assertEqual(result.status, SolveStatus.UNRESOLVED)
        self.assertEqual(result.solver_status, "UNKNOWN")
        self.assertEqual(result.sessions, ())

    def test_rejects_invalid_time_limits(self) -> None:
        """Reject negative and non-finite time limits before calling CP-SAT."""
        for time_limit in (-1, float("inf"), float("nan")):
            with self.subTest(time_limit=time_limit), self.assertRaises(ValueError):
                solve_schedule(self.request, time_limit_seconds=time_limit)

    def test_reports_solver_model_errors_separately(self) -> None:
        """Keep a CP-SAT model error separate from the student's infeasibility."""
        with patch.object(
            cp_model.CpSolver, "solve", return_value=cp_model.MODEL_INVALID
        ):
            result = solve_schedule(self.request)
        self.assertEqual(result.status, SolveStatus.SOLVER_ERROR)
        self.assertEqual(result.solver_status, "MODEL_INVALID")
        self.assertEqual(result.sessions, ())

    def test_withholds_sessions_when_validation_fails(self) -> None:
        """Returning an assignment from the solver does not validate that plan."""
        issues = (Violation(ViolationCode.BUSY, "lab"),)
        with patch("scheduling.solver.validate_schedule", return_value=issues):
            result = solve_schedule(self.request)
        self.assertEqual(result.status, SolveStatus.INVALID_PLAN)
        self.assertEqual(result.sessions, ())
        self.assertEqual(result.violations, issues)
