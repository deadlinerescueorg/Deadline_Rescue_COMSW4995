"""Availability and local daily limits shared by plans and their validator."""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime

from scheduling.models import ScheduleRequest, Session, Task, TimeInterval
from scheduling.solver import SolveStatus, solve_schedule
from scheduling.validation import Violation, ViolationCode, validate_schedule


def instant(hour: int, minute: int = 0) -> datetime:
    """Build a UTC time on the fixture day."""
    return datetime(2026, 11, 25, hour, minute, tzinfo=UTC)


class AvailabilityTests(unittest.TestCase):
    """Check that the solver and validator enforce the availability inputs."""

    def setUp(self) -> None:
        """Start from a confirmed 30-minute task."""
        self.request = ScheduleRequest(
            start_date=date(2026, 11, 25),
            timezone="America/New_York",
            now=instant(14),
            tasks=(Task("lab", instant(16), 30),),
        )

    def test_available_intervals_are_combined_before_checking_blocks(self) -> None:
        """Combine touching or overlapping windows and require full coverage."""
        request = replace(
            self.request,
            study_windows=(
                TimeInterval(instant(14, 20), instant(14, 40)),
                TimeInterval(instant(14, 15), instant(14, 25)),
                TimeInterval(instant(14), instant(14, 15)),
            ),
        )
        valid = Session("lab", instant(14), instant(14, 30))
        partial = Session("lab", instant(14, 30), instant(15))
        result = solve_schedule(request)
        self.assertEqual(result.status, SolveStatus.FEASIBLE)
        self.assertEqual(result.sessions, (valid,))
        self.assertEqual(validate_schedule(request, (valid,)), ())
        self.assertEqual(
            validate_schedule(request, (partial,)),
            (Violation(ViolationCode.OUTSIDE_STUDY_WINDOWS, "lab"),),
        )

    def test_explicitly_empty_windows_allow_no_work(self) -> None:
        """An empty set of windows differs from unspecified availability."""
        request = replace(self.request, study_windows=())
        session = Session("lab", instant(14), instant(14, 30))
        self.assertEqual(solve_schedule(request).status, SolveStatus.INFEASIBLE)
        self.assertEqual(
            validate_schedule(request, (session,)),
            (Violation(ViolationCode.OUTSIDE_STUDY_WINDOWS, "lab"),),
        )

    def test_available_windows_do_not_bridge_a_gap(self) -> None:
        """Study windows separated by a minute do not cover the whole block."""
        request = replace(
            self.request,
            study_windows=(
                TimeInterval(instant(14), instant(14, 15)),
                TimeInterval(instant(14, 16), instant(14, 30)),
            ),
        )
        self.assertEqual(solve_schedule(request).status, SolveStatus.INFEASIBLE)
        session = Session("lab", instant(14), instant(14, 30))
        self.assertEqual(
            validate_schedule(request, (session,)),
            (Violation(ViolationCode.OUTSIDE_STUDY_WINDOWS, "lab"),),
        )

    def test_daily_limit_uses_local_days_across_utc_midnight(self) -> None:
        """Two sessions on one local day cannot each use the full allowance."""
        start = instant(23, 30)
        middle = datetime(2026, 11, 26, tzinfo=UTC)
        end = middle.replace(minute=30)
        request = replace(
            self.request,
            study_windows=(TimeInterval(start, end),),
            tasks=(Task("lab", middle, 30), Task("essay", end, 30)),
            daily_max_minutes=45,
        )
        sessions = (Session("lab", start, middle), Session("essay", middle, end))
        self.assertEqual(solve_schedule(request).status, SolveStatus.INFEASIBLE)
        self.assertEqual(
            validate_schedule(request, sessions),
            (Violation(ViolationCode.DAILY_LIMIT, day=date(2026, 11, 25)),),
        )
        at_limit = replace(request, daily_max_minutes=60)
        self.assertEqual(solve_schedule(at_limit).sessions, sessions)
        self.assertEqual(validate_schedule(at_limit, sessions), ())

    def test_daily_cap_resets_at_local_midnight(self) -> None:
        """Separate the two days even when UTC assigns the same date."""
        start = datetime(2026, 11, 26, 4, 30, tzinfo=UTC)
        middle = start.replace(hour=5, minute=0)
        end = middle.replace(minute=30)
        request = replace(
            self.request,
            study_windows=(TimeInterval(start, end),),
            tasks=(Task("lab", end, 60),),
            daily_max_minutes=30,
        )
        sessions = (Session("lab", start, middle), Session("lab", middle, end))
        self.assertEqual(solve_schedule(request).sessions, sessions)
        self.assertEqual(validate_schedule(request, sessions), ())

    def test_daily_cap_counts_both_copies_of_repeated_local_time(self) -> None:
        """Count elapsed study time across the autumn DST transition."""
        start = datetime(2026, 11, 1, 5, tzinfo=UTC)
        first_end = start.replace(minute=30)
        second_start = start.replace(hour=6)
        end = second_start.replace(minute=30)
        request = replace(
            self.request,
            start_date=date(2026, 11, 1),
            now=start,
            study_windows=(
                TimeInterval(start, first_end),
                TimeInterval(second_start, end),
            ),
            tasks=(Task("lab", end, 60),),
            daily_max_minutes=30,
        )
        sessions = (Session("lab", start, first_end), Session("lab", second_start, end))
        self.assertEqual(solve_schedule(request).status, SolveStatus.INFEASIBLE)
        self.assertEqual(
            validate_schedule(request, sessions),
            (Violation(ViolationCode.DAILY_LIMIT, day=date(2026, 11, 1)),),
        )

    def test_splits_session_crossing_local_midnight_between_two_limits(self) -> None:
        """Account for a 15-minute clock change that shifted the UTC grid."""
        start = datetime(1986, 1, 1, 18, tzinfo=UTC)
        end = start.replace(minute=30)
        request = replace(
            self.request,
            start_date=date(1985, 12, 31),
            timezone="Asia/Kathmandu",
            now=start,
            study_windows=(TimeInterval(start, end),),
            tasks=(Task("lab", end, 30),),
            daily_max_minutes=15,
        )
        session = Session("lab", start, end)
        self.assertEqual(solve_schedule(request).sessions, (session,))
        self.assertEqual(validate_schedule(request, (session,)), ())
        shorter = replace(request, daily_max_minutes=14)
        self.assertEqual(solve_schedule(shorter).status, SolveStatus.INFEASIBLE)
        self.assertEqual(
            validate_schedule(shorter, (session,)),
            (
                Violation(ViolationCode.DAILY_LIMIT, day=date(1986, 1, 1)),
                Violation(ViolationCode.DAILY_LIMIT, day=date(1986, 1, 2)),
            ),
        )

    def test_zero_invalid_and_oversized_daily_limits(self) -> None:
        """A zero limit blocks work and arbitrarily high limits add no bound."""
        for invalid in (-1, 29.5, True):
            with self.subTest(limit=invalid), self.assertRaises(ValueError):
                replace(self.request, daily_max_minutes=invalid)  # type: ignore[arg-type]
        zero = replace(self.request, daily_max_minutes=0)
        self.assertEqual(solve_schedule(zero).status, SolveStatus.INFEASIBLE)
        large = replace(self.request, daily_max_minutes=10**25)
        self.assertEqual(solve_schedule(large).status, SolveStatus.FEASIBLE)
