"""Reasons given for moved blocks in deterministic replan explanations."""

import unittest
from datetime import UTC, date, datetime, timedelta

from scheduling.explain import explain_changes
from scheduling.models import (
    BusyInterval,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.replan import MovedSession, PlanDiff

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
