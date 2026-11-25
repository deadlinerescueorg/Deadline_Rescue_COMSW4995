"""Tests for prerequisite ordering in the solver and validator."""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime

from scheduling.models import BusyInterval, ScheduleRequest, Session, Task
from scheduling.solver import SolveStatus, solve_schedule
from scheduling.validation import Violation, ViolationCode, validate_schedule


def instant(hour: int, minute: int = 0) -> datetime:
    """Build a UTC instant on the fixture day."""
    return datetime(2026, 11, 25, hour, minute, tzinfo=UTC)


class PrerequisiteTests(unittest.TestCase):
    """Check dependency graphs, scheduled ordering and already finished work."""

    def setUp(self) -> None:
        """Create a task with a prerequisite and a gap in available time."""
        self.lab = Task("lab", instant(16, 30), 60)
        self.report = Task("report", instant(16, 30), 30, prerequisite_ids=("lab",))
        self.request = ScheduleRequest(
            start_date=date(2026, 11, 25),
            timezone="America/New_York",
            now=instant(14),
            tasks=(self.report, self.lab),
            busy=(BusyInterval(instant(14, 30), instant(15)),),
        )

    def test_solver_orders_chained_and_multiple_prerequisites(self) -> None:
        """Finish all prerequisites before the first block of dependent work."""
        reading = Task("reading", instant(16, 30), 30)
        lab = replace(self.lab, prerequisite_ids=(reading.id,))
        report = replace(self.report, prerequisite_ids=(lab.id, reading.id))
        request = replace(self.request, tasks=(report, lab, reading))
        result = solve_schedule(request)
        self.assertEqual(result.status, SolveStatus.FEASIBLE)
        self.assertEqual(
            result.sessions,
            (
                Session(reading.id, instant(14), instant(14, 30)),
                Session(lab.id, instant(15), instant(15, 30)),
                Session(lab.id, instant(15, 30), instant(16)),
                Session(report.id, instant(16), instant(16, 30)),
            ),
        )
        self.assertEqual(validate_schedule(request, result.sessions[::-1]), ())

    def test_ordering_can_make_an_otherwise_feasible_request_infeasible(self) -> None:
        """The dependent's deadline can leave too little prerequisite time."""
        early = replace(self.report, due=instant(14, 30))
        request = replace(self.request, tasks=(early, self.lab))
        self.assertEqual(solve_schedule(request).status, SolveStatus.INFEASIBLE)
        independent = replace(early, prerequisite_ids=())
        self.assertEqual(
            solve_schedule(replace(request, tasks=(independent, self.lab))).status,
            SolveStatus.FEASIBLE,
        )

    def test_validator_rejects_prerequisite_work_after_dependent_starts(self) -> None:
        """Early partial prerequisite work does not satisfy the dependency."""
        sessions = (
            Session(self.lab.id, instant(14), instant(14, 30)),
            Session(self.report.id, instant(15), instant(15, 30)),
            Session(self.lab.id, instant(15, 30), instant(16)),
        )
        expected = Violation(
            ViolationCode.PREREQUISITE, self.report.id, prerequisite_id=self.lab.id
        )
        self.assertEqual(validate_schedule(self.request, sessions[::-1]), (expected,))

    def test_validator_rejects_a_missing_or_incomplete_prerequisite(self) -> None:
        """Report unsatisfied prerequisite work even if all its blocks are early."""
        prerequisite = Session(self.lab.id, instant(14), instant(14, 30))
        dependent = Session(self.report.id, instant(15), instant(15, 30))
        for sessions in ((dependent,), (prerequisite, dependent)):
            with self.subTest(sessions=sessions):
                self.assertEqual(
                    validate_schedule(self.request, sessions),
                    (
                        Violation(ViolationCode.EFFORT, self.lab.id),
                        Violation(
                            ViolationCode.PREREQUISITE,
                            self.report.id,
                            prerequisite_id=self.lab.id,
                        ),
                    ),
                )

    def test_already_complete_prerequisite_uses_no_future_time(self) -> None:
        """A prerequisite with zero remaining work can immediately be followed."""
        done = replace(self.lab, due=instant(13), remaining_minutes=0)
        early = replace(self.report, due=instant(14, 30))
        request = replace(self.request, tasks=(done, early))
        result = solve_schedule(request)
        self.assertEqual(result.status, SolveStatus.FEASIBLE)
        self.assertEqual(
            result.sessions, (Session(early.id, instant(14), instant(14, 30)),)
        )
        self.assertEqual(validate_schedule(request, result.sessions), ())

    def test_already_complete_dependent_needs_no_future_block(self) -> None:
        """Apply ordering to proposed sessions for unfinished work."""
        done = replace(self.report, remaining_minutes=0)
        request = replace(self.request, tasks=(done, self.lab))
        result = solve_schedule(request)
        self.assertEqual(result.status, SolveStatus.FEASIBLE)
        self.assertEqual(
            [session.task_id for session in result.sessions], [self.lab.id] * 2
        )
        self.assertEqual(validate_schedule(request, result.sessions), ())

    def test_rejects_unknown_repeated_and_cyclic_prerequisites(self) -> None:
        """Fail construction for malformed dependency graphs."""
        for ids, error in (
            (("missing",), "Unknown prerequisite"),
            (("lab", "lab"), "unique"),
            (("report",), "cycle"),
        ):
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, error):
                report = replace(self.report, prerequisite_ids=ids)
                replace(self.request, tasks=(report, self.lab))
        with self.assertRaisesRegex(ValueError, "cycle"):
            lab = replace(self.lab, prerequisite_ids=(self.report.id,))
            replace(self.request, tasks=(self.report, lab))
