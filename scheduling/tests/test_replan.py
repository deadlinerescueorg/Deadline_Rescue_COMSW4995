"""Verify completed history and remaining-work constraints on replanning."""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from ortools.sat.python import cp_model

from scheduling.models import BusyInterval, ScheduleRequest, Session, Task, TimeInterval
from scheduling.replan import MovedSession, PlanDiff, replan_schedule
from scheduling.solver import SolveStatus
from scheduling.tests.test_solver import conflicting_replan
from scheduling.validation import Violation, ViolationCode, validate_schedule


def instant(hour: int, minute: int = 0) -> datetime:
    """Build a UTC instant on the fixture day."""
    return datetime(2026, 11, 25, hour, minute, tzinfo=UTC)


class ReplanTests(unittest.TestCase):
    """Exercise a revised availability and remaining-effort snapshot."""

    def setUp(self) -> None:
        """A 30-minute completed block and newly unavailable future time."""
        zone = ZoneInfo("America/New_York")
        self.completed = Session(
            "lab", instant(14).astimezone(zone), instant(14, 30).astimezone(zone)
        )
        self.request = ScheduleRequest(
            start_date=date(2026, 11, 25),
            timezone=zone.key,
            now=instant(15),
            tasks=(Task("lab", instant(16), 30),),
            busy=(BusyInterval(instant(14), instant(15, 30)),),
            study_windows=(TimeInterval(instant(15), instant(16)),),
            daily_max_minutes=60,
            completed_sessions=(self.completed,),
        )
        self.future = Session("lab", instant(15, 30), instant(16))

    def test_preserves_completed_work_and_schedules_remaining_minutes_once(
        self,
    ) -> None:
        """Keep historical records verbatim despite newly changed constraints."""
        result = replan_schedule(self.request)
        self.assertEqual(result.completed_sessions, (self.completed,))
        self.assertIs(result.completed_sessions[0], self.completed)
        self.assertEqual(result.schedule.status, SolveStatus.FEASIBLE)
        self.assertEqual(result.schedule.sessions, (self.future,))
        self.assertEqual(result.changes, PlanDiff(added=(self.future,)))
        self.assertEqual(validate_schedule(self.request, (self.future,)), ())

    def test_completed_work_uses_same_day_capacity_even_for_an_old_task(self) -> None:
        """Completed work consumes budget but stays separate from task effort."""
        completed = replace(self.completed, task_id="out-of-scope-task")
        request = replace(
            self.request, completed_sessions=(completed,), daily_max_minutes=30
        )
        result = replan_schedule(request, previous_sessions=(self.future,))
        self.assertEqual(result.schedule.status, SolveStatus.INFEASIBLE)
        self.assertEqual(result.schedule.sessions, ())
        self.assertEqual(result.completed_sessions, (completed,))
        self.assertIsNone(result.changes)
        self.assertEqual(
            validate_schedule(request, (self.future,)),
            (Violation(ViolationCode.DAILY_LIMIT, day=date(2026, 11, 25)),),
        )

    def test_uses_next_day_when_completed_work_already_exceeds_revised_cap(
        self,
    ) -> None:
        """A lowered cap can prevent new work today without changing history."""
        old = Session("lab", instant(13, 30), instant(14))
        next_start = datetime(2026, 11, 26, 5, tzinfo=UTC)
        next_end = next_start.replace(minute=30)
        request = replace(
            self.request,
            tasks=(Task("lab", next_end, 30),),
            study_windows=(
                TimeInterval(self.future.start, self.future.end),
                TimeInterval(next_start, next_end),
            ),
            completed_sessions=(self.completed, old),
            daily_max_minutes=30,
        )
        result = replan_schedule(request)
        self.assertEqual(result.completed_sessions, (self.completed, old))
        self.assertEqual(
            result.schedule.sessions, (Session("lab", next_start, next_end),)
        )
        self.assertEqual(validate_schedule(request, result.schedule.sessions), ())

    def test_preserves_history_if_the_search_is_unresolved(self) -> None:
        """A zero solver budget still returns the completed records."""
        request, previous = conflicting_replan()
        request = replace(request, completed_sessions=(self.completed,))
        # Without a complete hint to fall back on, a zero budget is unresolved.
        with (
            patch("scheduling.solver._relabel", return_value=None),
            patch("scheduling.solver._repair", return_value=None),
            patch("scheduling.solver._greedy_assignment", return_value={}),
        ):
            result = replan_schedule(
                request, previous_sessions=previous, time_limit_seconds=0
            )
        self.assertEqual(result.schedule.status, SolveStatus.UNRESOLVED)
        self.assertEqual(result.schedule.sessions, ())
        self.assertEqual(result.completed_sessions, (self.completed,))
        self.assertIsNone(result.changes)

    def test_keeps_as_many_future_blocks_as_the_revised_constraints_allow(self) -> None:
        """Move the conflicting block while keeping the two usable old blocks."""
        zone = ZoneInfo("America/New_York")
        request = replace(
            self.request,
            study_windows=(TimeInterval(instant(15), instant(17)),),
            tasks=(Task("lab", instant(17), 60), Task("essay", instant(17), 30)),
            daily_max_minutes=120,
        )
        old_lab = Session("lab", instant(16, 30), instant(17))
        old_essay = Session("essay", instant(16), instant(16, 30))
        previous = (
            self.completed,
            Session("lab", instant(15), instant(15, 30)),
            replace(
                old_essay,
                start=old_essay.start.astimezone(zone),
                end=old_essay.end.astimezone(zone),
            ),
            old_lab,
        )
        result = replan_schedule(request, previous_sessions=previous)
        self.assertEqual(result.schedule.status, SolveStatus.OPTIMAL)
        self.assertEqual(result.schedule.solver_status, "OPTIMAL")
        self.assertEqual(result.schedule.sessions, (self.future, old_essay, old_lab))
        self.assertEqual(result.completed_sessions, (self.completed,))
        self.assertEqual(
            result.changes, PlanDiff(moved=(MovedSession(previous[1], self.future),))
        )
        self.assertEqual(validate_schedule(request, result.schedule.sessions), ())

    def test_replans_when_original_work_is_past_or_absent(self) -> None:
        """Past and vanished tasks need no match in the new future plan."""
        removed = replace(self.future, task_id="removed")
        result = replan_schedule(
            self.request, previous_sessions=(self.completed, removed)
        )
        self.assertEqual(result.schedule.status, SolveStatus.FEASIBLE)
        self.assertEqual(result.schedule.sessions, (self.future,))
        self.assertEqual(
            result.changes, PlanDiff(added=(self.future,), removed=(removed,))
        )

    def test_changes_match_remaining_blocks_by_task_in_time_order(self) -> None:
        """Match moves chronologically and leave surplus old blocks as removed."""
        request = replace(
            self.request,
            study_windows=(TimeInterval(instant(15, 30), instant(17)),),
            tasks=(
                Task("lab", instant(16, 30), 60),
                Task("essay", instant(17), 30, prerequisite_ids=("lab",)),
            ),
            daily_max_minutes=120,
        )
        first_old = Session("lab", instant(15), instant(15, 30))
        second_old = Session("lab", instant(17), instant(17, 30))
        third_old = Session("lab", instant(17, 30), instant(18))
        missed = Session("lab", instant(14, 30), instant(15))
        removed = Session("removed", instant(18), instant(18, 30))
        result = replan_schedule(
            request,
            previous_sessions=(
                removed,
                third_old,
                self.completed,
                second_old,
                missed,
                first_old,
            ),
        )
        self.assertEqual(
            result.changes,
            PlanDiff(
                moved=(
                    MovedSession(first_old, self.future),
                    MovedSession(
                        second_old, Session("lab", instant(16), instant(16, 30))
                    ),
                ),
                added=(Session("essay", instant(16, 30), instant(17)),),
                removed=(third_old, removed),
            ),
        )

    def test_zero_future_work_can_remove_an_old_block(self) -> None:
        """A feasible empty result produces changes and deduplicates old blocks."""
        request = replace(self.request, tasks=())
        result = replan_schedule(
            request, previous_sessions=(self.future, self.completed, self.future)
        )
        self.assertEqual(result.schedule.status, SolveStatus.FEASIBLE)
        self.assertEqual(result.schedule.sessions, ())
        self.assertEqual(result.changes, PlanDiff(removed=(self.future,)))

    def test_feasible_replan_without_optimality_proof(self) -> None:
        """Keep the candidate while reporting that optimality was unproven."""
        solve = cp_model.CpSolver.solve

        def solve_without_certificate(
            solver: cp_model.CpSolver,
            model: cp_model.CpModel,
            callback: cp_model.CpSolverSolutionCallback | None = None,
        ) -> cp_model.CpSolverStatus:
            del callback  # Without the callback nothing certifies retention.
            solve(solver, model)
            return cp_model.FEASIBLE

        request, previous = conflicting_replan()
        with patch.object(cp_model.CpSolver, "solve", solve_without_certificate):
            result = replan_schedule(request, previous_sessions=previous)
        self.assertEqual(result.schedule.status, SolveStatus.FEASIBLE)
        self.assertEqual(result.schedule.solver_status, "FEASIBLE")
        self.assertIsNotNone(result.changes)
        self.assertEqual(validate_schedule(request, result.schedule.sessions), ())

    def test_rejects_a_previous_session_with_invalid_duration(self) -> None:
        """Validate the input timestamps before using them as preferences."""
        short = replace(self.future, end=instant(15, 45))
        with self.assertRaisesRegex(ValueError, "30-minute"):
            replan_schedule(self.request, previous_sessions=(short,))

    def test_rejects_malformed_and_overlapping_history(self) -> None:
        """Allow only disjoint, timestamped blocks completed by the new cutoff."""
        cases = (
            (replace(self.completed, task_id=""),),
            (replace(self.completed, start=self.completed.start.replace(tzinfo=None)),),
            (Session("lab", instant(14), instant(14, 15)),),
            (Session("lab", instant(15), instant(15, 30)),),
            (self.completed, self.completed),
            (self.completed, Session("another", instant(14, 15), instant(14, 45))),
        )
        for history in cases:
            with self.subTest(history=history), self.assertRaises(ValueError):
                replace(self.request, completed_sessions=history)
