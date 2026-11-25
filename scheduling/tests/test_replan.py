"""Verify completed history and remaining-work constraints on replanning."""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from scheduling.models import BusyInterval, ScheduleRequest, Session, Task, TimeInterval
from scheduling.replan import replan_schedule
from scheduling.solver import SolveStatus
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
        self.assertEqual(validate_schedule(self.request, (self.future,)), ())

    def test_completed_work_uses_same_day_capacity_even_for_an_old_task(self) -> None:
        """Completed work consumes budget but stays separate from task effort."""
        completed = replace(self.completed, task_id="out-of-scope-task")
        request = replace(
            self.request, completed_sessions=(completed,), daily_max_minutes=30
        )
        result = replan_schedule(request)
        self.assertEqual(result.schedule.status, SolveStatus.INFEASIBLE)
        self.assertEqual(result.schedule.sessions, ())
        self.assertEqual(result.completed_sessions, (completed,))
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
        result = replan_schedule(self.request, time_limit_seconds=0)
        self.assertEqual(result.schedule.status, SolveStatus.UNRESOLVED)
        self.assertEqual(result.schedule.sessions, ())
        self.assertEqual(result.completed_sessions, (self.completed,))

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
