"""Reasons given for moved blocks in deterministic replan explanations."""

import unittest
from datetime import UTC, date, datetime, timedelta

from scheduling.explain import capacity_shortfalls, explain_changes
from scheduling.models import (
    BusyInterval,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.replan import MovedSession, PlanDiff
from scheduling.validation import validate_schedule

START = datetime(2026, 11, 25, 15, tzinfo=UTC)
OLD = Session("a", START, START + timedelta(minutes=30))
NEW = Session("a", START + timedelta(hours=3), START + timedelta(hours=3, minutes=30))
MOVED = PlanDiff(moved=(MovedSession(OLD, NEW),))


def request(
    *,
    busy: tuple[BusyInterval, ...] = (),
    study_windows: tuple[TimeInterval, ...] | None = None,
) -> ScheduleRequest:
    """Build a UTC request with one task due the next day."""
    return ScheduleRequest(
        date(2026, 11, 25),
        "UTC",
        datetime(2026, 11, 25, 14, tzinfo=UTC),
        (Task("a", START + timedelta(days=1), 30),),
        busy=busy,
        study_windows=study_windows,
    )


class MoveReasonTests(unittest.TestCase):
    """Each moved block names the input change that displaced it."""

    def test_old_time_outside_new_study_hours(self) -> None:
        """A block outside the student's new study hours says so."""
        evening = (
            TimeInterval(START + timedelta(hours=2), START + timedelta(hours=6)),
        )
        (line,) = explain_changes(MOVED, request(study_windows=evening), {"a": "Essay"})
        self.assertIn("outside your study hours", line)

    def test_busy_time_takes_precedence(self) -> None:
        """A block that now collides with busy time names the busy time."""
        busy = (BusyInterval(OLD.start, OLD.end),)
        (line,) = explain_changes(MOVED, request(busy=busy), {})
        self.assertIn("overlaps busy or blocked time", line)

    def test_other_changes_when_the_old_time_is_still_open(self) -> None:
        """A block whose old time is still allowed was moved for other work."""
        windows = (TimeInterval(START, START + timedelta(hours=6)),)
        for windows_or_none in (None, windows):
            with self.subTest(windows=windows_or_none):
                (line,) = explain_changes(
                    MOVED, request(study_windows=windows_or_none), {}
                )
                self.assertIn("other changes needed that time", line)


if __name__ == "__main__":
    unittest.main()


class MidnightCapacityTests(unittest.TestCase):
    """Capacity certificates charge blocks by local-day overlap, like validation."""

    def straddling(self, daily_max_minutes: int) -> ScheduleRequest:
        """Kathmandu shifted by 15 minutes, so one free block spans local midnight."""
        start = datetime(1986, 1, 1, 18, tzinfo=UTC)
        end = start + timedelta(minutes=30)
        return ScheduleRequest(
            date(1985, 12, 31),
            "Asia/Kathmandu",
            start,
            (Task("lab", end, 30),),
            study_windows=(TimeInterval(start, end),),
            daily_max_minutes=daily_max_minutes,
        )

    def test_block_split_across_two_days_fits_two_small_limits(self) -> None:
        """A block using 15 minutes on each day fits 15-minute daily limits."""
        request = self.straddling(15)
        (window,) = request.study_windows or ()
        self.assertEqual(
            validate_schedule(request, (Session("lab", window.start, window.end),)), ()
        )
        self.assertEqual(capacity_shortfalls(request), [])

    def test_block_over_either_day_limit_is_not_counted(self) -> None:
        """A 14-minute limit rejects the block, so one block is a shortfall."""
        (shortfall,) = capacity_shortfalls(self.straddling(14))
        self.assertEqual(
            (shortfall.required_minutes, shortfall.available_minutes), (30, 0)
        )
