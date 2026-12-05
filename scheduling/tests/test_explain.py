"""Reasons given for moved blocks in deterministic replan explanations."""

import unittest
from datetime import UTC, date, datetime, timedelta

from scheduling.explain import (
    capacity_shortfalls,
    duration_words,
    explain_changes,
    local_label,
    local_range,
)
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


class HumaneFormatTests(unittest.TestCase):
    """Durations and times read the way the UI shows them."""

    def test_durations_use_words_and_drop_empty_parts(self) -> None:
        """Hours and minutes in words; minutes alone under an hour."""
        self.assertEqual(duration_words(1020), "17 hours")
        self.assertEqual(duration_words(150), "2 hours 30 minutes")
        self.assertEqual(duration_words(60), "1 hour")
        self.assertEqual(duration_words(75), "1 hour 15 minutes")
        self.assertEqual(duration_words(45), "45 minutes")
        self.assertEqual(duration_words(1), "1 minute")

    def test_times_are_twelve_hour_with_am_pm(self) -> None:
        """Labels match the UI ("Fri, Dec 11, 9:00 AM") with no zero padding."""
        zone = "America/New_York"
        morning = datetime(2026, 12, 11, 14, tzinfo=UTC)
        self.assertEqual(local_label(morning, zone), "Fri, Dec 11, 9:00 AM")
        noon = datetime(2026, 12, 4, 17, 5, tzinfo=UTC)
        self.assertEqual(local_label(noon, zone), "Fri, Dec 4, 12:05 PM")
        midnight = datetime(2026, 12, 4, 5, tzinfo=UTC)
        self.assertEqual(local_label(midnight, zone), "Fri, Dec 4, 12:00 AM")

    def test_ranges_share_one_meridiem_when_they_can(self) -> None:
        """A range inside one half of the day names AM or PM once."""
        zone = "America/New_York"
        start = datetime(2026, 12, 11, 15, tzinfo=UTC)
        across = Session("a", start, start + timedelta(hours=4))
        self.assertEqual(local_range(across, zone), "Fri, Dec 11, 10:00 AM-2:00 PM")
        within = Session("a", start, start + timedelta(hours=1))
        self.assertEqual(local_range(within, zone), "Fri, Dec 11, 10:00-11:00 AM")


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


class GroupedChangeTests(unittest.TestCase):
    """Runs of 30-minute blocks are explained as one session."""

    def blocks(self, task: str, first: datetime, count: int) -> list[Session]:
        """Return ``count`` back-to-back blocks of ``task`` from ``first``."""
        step = timedelta(minutes=30)
        return [
            Session(task, first + i * step, first + (i + 1) * step)
            for i in range(count)
        ]

    def test_a_moved_session_is_one_line(self) -> None:
        """Four moved blocks read as one two-hour move."""
        old = self.blocks("a", START, 4)
        new = self.blocks("a", START + timedelta(hours=4), 4)
        diff = PlanDiff(
            moved=tuple(MovedSession(o, n) for o, n in zip(old, new, strict=True))
        )
        (line,) = explain_changes(diff, request(), {"a": "Lab Report 4"})
        self.assertEqual(
            line,
            "Lab Report 4: moved from Wed, Nov 25, 3:00-5:00 PM to "
            "Wed, Nov 25, 7:00-9:00 PM because other changes needed that time.",
        )

    def test_added_and_removed_runs_are_grouped_in_start_order(self) -> None:
        """Runs merge per task, and unrelated sessions stay separate."""
        added = self.blocks("a", START, 2) + self.blocks("b", START, 1)
        removed = self.blocks("a", START + timedelta(hours=3), 3)
        lines = explain_changes(
            PlanDiff(added=tuple(reversed(added)), removed=tuple(removed)),
            request(),
            {"a": "Essay", "b": "Quiz"},
        )
        self.assertEqual(
            lines,
            [
                "Essay: added Wed, Nov 25, 3:00-4:00 PM.",
                "Quiz: added Wed, Nov 25, 3:00-3:30 PM.",
                "Essay: removed Wed, Nov 25, 6:00-7:30 PM; it is no longer needed "
                "or no longer fits.",
            ],
        )

    def test_non_adjacent_moves_stay_separate(self) -> None:
        """A gap between old times keeps two moves apart."""
        first, second = (
            self.blocks("a", START, 1)[0],
            Session(
                "a", START + timedelta(hours=1), START + timedelta(hours=1, minutes=30)
            ),
        )
        diff = PlanDiff(
            moved=(
                MovedSession(first, NEW),
                MovedSession(
                    second, Session("a", NEW.end, NEW.end + timedelta(minutes=30))
                ),
            )
        )
        self.assertEqual(len(explain_changes(diff, request(), {})), 2)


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
