"""Scale tests: a realistic semester crunch over the full open 14-day window.

Thirty tasks with staggered deadlines need about 64% of all 672 open
half-hour blocks. Before the flow model, prefix chains and solution hints,
these requests ran into the five-second limit and came back ``unresolved``.
"""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from time import perf_counter

from scheduling.models import BusyInterval, ScheduleRequest, Task
from scheduling.replan import replan_schedule
from scheduling.solver import SolveStatus, solve_schedule
from scheduling.validation import validate_schedule

TASKS = 30
# Generous wall-clock bound for slow CI runners; the solver budget is 5 s.
MAX_SECONDS = 10.0
SOLVED = (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL)


def crunch(*, chained: bool, daily_max_minutes: int | None = None) -> ScheduleRequest:
    """Build the 30-task request; ``chained`` links each course's three tasks."""
    base = ScheduleRequest(
        date(2026, 11, 30),
        "America/New_York",
        datetime(2026, 11, 30, 5, tzinfo=UTC),
        (),
        daily_max_minutes=daily_max_minutes,
    )
    tasks = tuple(
        Task(
            f"t{index:02}",
            base.window_start + timedelta(days=1 + index * 13 // (TASKS - 1)),
            400 + 7 * (index % 5),
            (f"t{index - 1:02}",) if chained and index % 3 else (),
        )
        for index in range(TASKS)
    )
    return replace(base, tasks=tasks)


class SolverScaleTests(unittest.TestCase):
    """Heavy open-horizon workloads solve well within the default limit."""

    def assert_solved_quickly(self, started: float, status: SolveStatus) -> None:
        """Check that a plan was found within the generous wall-clock bound."""
        self.assertIn(status, SOLVED)
        self.assertLess(perf_counter() - started, MAX_SECONDS)

    def test_first_drafts_at_scale(self) -> None:
        """Independent, capped and chained crunches all yield valid plans."""
        self.assertEqual(len(crunch(chained=False).tasks), TASKS)
        for chained in (False, True):
            for cap in (None, 1260):
                with self.subTest(chained=chained, cap=cap):
                    request = crunch(chained=chained, daily_max_minutes=cap)
                    required = sum(task.required_blocks for task in request.tasks)
                    self.assertGreater(required, 0.6 * 672)
                    started = perf_counter()
                    result = solve_schedule(request, time_limit_seconds=5)
                    self.assert_solved_quickly(started, result.status)
                    self.assertEqual(validate_schedule(request, result.sessions), ())

    def test_chained_replan_at_scale(self) -> None:
        """Lost afternoons force moves without losing the plan or the deadline."""
        request = crunch(chained=True)
        first = solve_schedule(request)
        busy = tuple(
            BusyInterval(
                request.window_start + timedelta(days=day, hours=14),
                request.window_start + timedelta(days=day, hours=16),
            )
            for day in range(2, 14, 3)
        )
        revised = replace(request, busy=busy)
        started = perf_counter()
        outcome = replan_schedule(
            revised, previous_sessions=first.sessions, time_limit_seconds=5
        )
        self.assert_solved_quickly(started, outcome.schedule.status)
        self.assertEqual(validate_schedule(revised, outcome.schedule.sessions), ())
        self.assertIsNotNone(outcome.changes)


if __name__ == "__main__":
    unittest.main()
