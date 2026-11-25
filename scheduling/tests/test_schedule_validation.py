"""Constraint tests with plans constructed independently of the solver."""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from scheduling.models import BusyInterval, ScheduleRequest, Session, Task
from scheduling.validation import ViolationCode, validate_schedule


def instant(hour: int, minute: int = 0) -> datetime:
    """Build a UTC instant on the standard fixture day."""
    return datetime(2026, 11, 25, hour, minute, tzinfo=UTC)


class ScheduleValidationTests(unittest.TestCase):
    """Check hard constraints directly against handcrafted plans."""

    def setUp(self) -> None:
        """Set up 90 minutes of work with a 30-minute calendar commitment."""
        self.task = Task("assignment", instant(16), 90)
        self.request = ScheduleRequest(
            start_date=date(2026, 11, 25),
            timezone="America/New_York",
            now=instant(14),
            tasks=(self.task,),
            busy=(
                BusyInterval(instant(14, 30), instant(15)),
                BusyInterval(instant(14, 45), instant(14, 50)),
            ),
        )
        self.plan = (
            Session("assignment", instant(14), instant(14, 30)),
            Session("assignment", instant(15), instant(15, 30)),
            Session("assignment", instant(15, 30), instant(16)),
        )

    def test_accepts_exact_deadline_and_touching_busy_boundaries(self) -> None:
        """Allow adjacency and exact deadlines even when sessions are unsorted."""
        self.assertEqual(validate_schedule(self.request, self.plan[::-1]), ())

    def test_rejects_work_during_multiple_imported_busy_intervals(self) -> None:
        """A session collides even when one busy interval contains another."""
        conflicting = Session("assignment", instant(14, 30), instant(15))
        issues = validate_schedule(self.request, (conflicting, *self.plan[1:]))
        self.assertEqual([issue.code for issue in issues], [ViolationCode.BUSY])
        self.assertEqual(issues[0].task_id, "assignment")

    def test_rejects_overlaps_across_tasks_and_duplicate_sessions(self) -> None:
        """The student can work on one assignment at a time."""
        other = Task("other", instant(16), 30)
        request = replace(self.request, tasks=(self.task, other))
        conflict = replace(self.plan[0], task_id=other.id)
        for candidate in (conflict, self.plan[0]):
            with self.subTest(candidate=candidate):
                issues = validate_schedule(request, (*self.plan, candidate))
                self.assertIn(ViolationCode.OVERLAP, {issue.code for issue in issues})

    def test_shortfalls_excess_and_rounding(self) -> None:
        """A plan covers precisely the number of whole blocks remaining."""
        task = replace(self.task, remaining_minutes=61)
        request = replace(self.request, tasks=(task,))
        self.assertEqual(validate_schedule(request, self.plan), ())
        over = replace(task, remaining_minutes=60)
        under = replace(task, remaining_minutes=120)
        for revised in (over, under, replace(task, remaining_minutes=0)):
            with self.subTest(remaining=revised.remaining_minutes):
                issues = validate_schedule(
                    replace(request, tasks=(revised,)), self.plan
                )
                self.assertEqual(
                    [issue.code for issue in issues], [ViolationCode.EFFORT]
                )
        self.assertEqual(
            validate_schedule(
                replace(request, tasks=(replace(task, remaining_minutes=0),)), ()
            ),
            (),
        )
        self.assertEqual(validate_schedule(replace(request, tasks=()), ()), ())

    def test_rejects_unknown_task_and_malformed_session(self) -> None:
        """Reject unknown references, naive dates and nonpositive intervals."""
        first = self.plan[0]
        unknown = replace(first, task_id="unknown")
        naive = replace(first, start=first.start.replace(tzinfo=None))
        backward = replace(first, end=instant(13))
        empty = replace(first, end=first.start)
        for candidate, code in (
            (unknown, ViolationCode.UNKNOWN_TASK),
            (naive, ViolationCode.INVALID_SESSION),
            (backward, ViolationCode.INVALID_SESSION),
            (empty, ViolationCode.INVALID_SESSION),
        ):
            with self.subTest(candidate=candidate):
                issues = validate_schedule(self.request, (*self.plan, candidate))
                self.assertIn(code, {issue.code for issue in issues})

    def test_rejects_off_grid_wrong_duration_past_and_late_work(self) -> None:
        """Reject one-minute boundary violations and partial time blocks."""
        request = replace(
            self.request,
            tasks=(replace(self.task, due=instant(15, 59)),),
            now=instant(14, 1),
        )
        issues = validate_schedule(request, self.plan)
        self.assertEqual(
            [issue.code for issue in issues],
            [ViolationCode.PAST, ViolationCode.DEADLINE],
        )
        first = self.plan[0]
        for session in (
            replace(first, start=instant(13, 59), end=instant(14, 29)),
            replace(first, end=instant(14, 29)),
        ):
            with self.subTest(session=session):
                issues = validate_schedule(self.request, (session, *self.plan[1:]))
                self.assertIn(ViolationCode.TIME_GRID, {issue.code for issue in issues})

    def test_rejects_sessions_beyond_either_window_boundary(self) -> None:
        """Treat the scheduling window as a range of local calendar days."""
        task = Task("assignment", datetime(2026, 12, 10, tzinfo=UTC), 30)
        request = replace(
            self.request, tasks=(task,), now=datetime(2026, 11, 24, tzinfo=UTC)
        )
        for start, end in (
            (
                datetime(2026, 11, 25, 4, 30, tzinfo=UTC),
                datetime(2026, 11, 25, 5, tzinfo=UTC),
            ),
            (
                datetime(2026, 12, 9, 5, tzinfo=UTC),
                datetime(2026, 12, 9, 5, 30, tzinfo=UTC),
            ),
        ):
            with self.subTest(start=start):
                issues = validate_schedule(request, (Session(task.id, start, end),))
                self.assertEqual(
                    [issue.code for issue in issues], [ViolationCode.OUTSIDE_WINDOW]
                )

    def test_fall_back_uses_distinct_instants_and_local_window_end(self) -> None:
        """Accept both copies of 01:00 and the last slot of a 337-hour window."""
        zone = ZoneInfo("America/New_York")
        repeated = datetime(2026, 11, 1, 1, tzinfo=zone)
        request = ScheduleRequest(
            start_date=date(2026, 10, 31),
            timezone=zone.key,
            now=datetime(2026, 10, 31, 4, tzinfo=UTC),
            tasks=(Task("assignment", datetime(2026, 11, 14, 5, tzinfo=UTC), 90),),
        )
        sessions = (
            Session("assignment", repeated, repeated.replace(minute=30)),
            Session(
                "assignment",
                repeated.replace(fold=1),
                repeated.replace(minute=30, fold=1),
            ),
            Session(
                "assignment",
                datetime(2026, 11, 14, 4, 30, tzinfo=UTC),
                datetime(2026, 11, 14, 5, tzinfo=UTC),
            ),
        )
        self.assertEqual(validate_schedule(request, sessions), ())

    def test_rejects_nonexistent_local_session(self) -> None:
        """A clock reading in the skipped spring hour is not an instant."""
        zone = ZoneInfo("America/New_York")
        start = datetime(2026, 3, 8, 2, tzinfo=zone)
        request = replace(
            self.request,
            start_date=date(2026, 3, 8),
            now=datetime(2026, 3, 8, 5, tzinfo=UTC),
            tasks=(Task("assignment", datetime(2026, 3, 8, 12, tzinfo=UTC), 30),),
            busy=(),
        )
        session = Session("assignment", start, start.replace(minute=30))
        issues = validate_schedule(request, (session,))
        self.assertIn(ViolationCode.INVALID_SESSION, {issue.code for issue in issues})

    def test_rejects_bad_input_before_validating_a_plan(self) -> None:
        """Invalid input is distinct from a well-formed plan violation."""
        with self.assertRaises(ValueError):
            replace(self.task, id="")
        with self.assertRaises(ValueError):
            replace(self.task, remaining_minutes=-1)
        with self.assertRaises(ValueError):
            replace(self.task, due=self.task.due.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            BusyInterval(instant(15), instant(14))
        with self.assertRaises(ValueError):
            replace(self.request, tasks=(self.task, self.task))
        with self.assertRaises(ValueError):
            replace(self.request, now=instant(14).replace(tzinfo=None))
        with self.assertRaises(ValueError):
            replace(self.request, timezone="Invalid/Zone")
        with self.assertRaises(ValueError):
            replace(self.request, start_date=date.max)
