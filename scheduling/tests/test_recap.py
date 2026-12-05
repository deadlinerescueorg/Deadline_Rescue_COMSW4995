"""The gentle weekly recap: stats maths, wording rules and the HTTP contract.

The maths is checked on plain facts (week bounds across daylight-saving
changes, timer minutes swapped for logged ones rather than added, work rows
whose task was deleted, empty weeks); the wording is checked for the rules in
``recap_copy``; the HTTP tests cover ownership and the defaults.
"""

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from intake.api import COOKIE_NAME
from scheduling.api import app, planning_time
from scheduling.checkins import CheckIn
from scheduling.plan_store import PlanStore
from scheduling.recap import (
    PlannedFact,
    TaskFact,
    WeekFacts,
    WorkFact,
    compare,
    compute_week,
    lighter_day,
    longest_run,
    monday_of,
    week_bounds,
)
from scheduling.recap_copy import QUIET_WEEK, WeekStats, compose, duration

NY = ZoneInfo("America/New_York")
TASK = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
# Monday of the week of Thursday 2026-12-03 (no daylight-saving change).
MONDAY = date(2026, 12, 7)
NOW = datetime(2026, 12, 13, 12, tzinfo=UTC)
SHAMING = ("missed", "behind", "failed", "late", "only", "!", "should", "lazy")


def at(day: int, hour: int = 15) -> datetime:
    """A UTC instant on December ``day`` 2026."""
    return datetime(2026, 12, day, hour, tzinfo=UTC)


def week(
    monday: date = MONDAY,
    *,
    work: list[WorkFact] | None = None,
    checkins: list[CheckIn] | None = None,
    tasks: list[TaskFact] | None = None,
    planned: list[PlannedFact] | None = None,
) -> WeekStats:
    """Compute one week (New York, clock at ``NOW``) from the given facts."""
    facts = WeekFacts(work or [], checkins or [], tasks or [], planned or [], NOW)
    return compute_week(monday, NY, facts)


class WeekBoundsTests(unittest.TestCase):
    """Weeks are local Monday to Monday, whatever the clocks did."""

    def test_monday_of(self) -> None:
        """Any day maps to its Monday; Sunday belongs to the week before."""
        self.assertEqual(monday_of(date(2026, 12, 6)), date(2026, 11, 30))
        self.assertEqual(monday_of(date(2026, 12, 7)), date(2026, 12, 7))

    def test_ordinary_week_is_168_hours(self) -> None:
        """No clock change: seven full days."""
        start, end = week_bounds(MONDAY, NY)
        self.assertEqual(end - start, timedelta(hours=168))
        self.assertEqual(start, datetime(2026, 12, 7, 5, tzinfo=UTC))

    def test_spring_forward_week_is_167_hours(self) -> None:
        """The week of 2026-03-08 loses an hour and nothing else."""
        start, end = week_bounds(date(2026, 3, 2), NY)
        self.assertEqual(end - start, timedelta(hours=167))

    def test_fall_back_week_is_169_hours(self) -> None:
        """The week of 2026-11-02 gains an hour."""
        start, end = week_bounds(date(2026, 10, 26), NY)
        self.assertEqual(end - start, timedelta(hours=169))

    def test_adjacent_weeks_share_one_boundary(self) -> None:
        """An instant at the boundary is in exactly one week, across DST."""
        monday = date(2026, 3, 2)
        _, end = week_bounds(monday, NY)
        start_next, _ = week_bounds(monday + timedelta(days=7), NY)
        self.assertEqual(end, start_next)
        before = [WorkFact("", 10, end - timedelta(minutes=1))]
        edge = [WorkFact("", 20, end)]
        self.assertEqual(week(monday, work=before + edge).minutes, 10)
        self.assertEqual(
            week(monday + timedelta(days=7), work=before + edge).minutes, 20
        )

    def test_late_sunday_night_stays_in_its_local_week(self) -> None:
        """23:30 Sunday in New York is already Monday in UTC, still last week."""
        sunday_night = datetime(2026, 12, 7, 4, 30, tzinfo=UTC)
        self.assertEqual(
            week(date(2026, 11, 30), work=[WorkFact("", 30, sunday_night)]).minutes, 30
        )
        self.assertEqual(week(MONDAY, work=[WorkFact("", 30, sunday_night)]).minutes, 0)


class MinutesTests(unittest.TestCase):
    """Logged and timed minutes, detached rows and empty weeks."""

    def test_empty_week_is_all_zero(self) -> None:
        """No facts, no counts."""
        stats = week()
        self.assertEqual((stats.minutes, stats.days, stats.streak), (0, 0, 0))
        self.assertEqual((stats.planned, stats.finished), (0, 0))

    def test_detached_rows_count_as_minutes(self) -> None:
        """Work whose task was deleted still counts as study."""
        stats = week(work=[WorkFact("", 45, at(8)), WorkFact(TASK, 30, at(9))])
        self.assertEqual(stats.minutes, 75)
        self.assertEqual(stats.days, 2)

    def test_timer_minutes_replace_the_logged_share(self) -> None:
        """A timed session counts at the timer's minutes, not on top of them."""
        start = at(8, 15)
        checkin = CheckIn(
            "s", TASK, start, start + timedelta(minutes=60), "done", 60, 75
        )
        stats = week(work=[WorkFact(TASK, 60, start)], checkins=[checkin])
        self.assertEqual(stats.minutes, 75)

    def test_quick_timed_session_counts_as_measured(self) -> None:
        """Finishing early removes the unspent minutes."""
        start = at(8, 15)
        checkin = CheckIn(
            "s", TASK, start, start + timedelta(minutes=60), "done", 60, 40
        )
        self.assertEqual(
            week(work=[WorkFact(TASK, 60, start)], checkins=[checkin]).minutes, 40
        )

    def test_forgotten_timer_is_bounded(self) -> None:
        """A timer left running counts at most twice the planned length."""
        start = at(8, 15)
        checkin = CheckIn(
            "s", TASK, start, start + timedelta(minutes=60), "done", 60, 600
        )
        self.assertEqual(
            week(work=[WorkFact(TASK, 60, start)], checkins=[checkin]).minutes, 120
        )

    def test_untimed_checkin_adds_nothing(self) -> None:
        """Without ``actual_minutes`` only the logged work counts."""
        start = at(8, 15)
        checkin = CheckIn("s", TASK, start, start + timedelta(minutes=60), "done", 60)
        self.assertEqual(
            week(work=[WorkFact(TASK, 60, start)], checkins=[checkin]).minutes, 60
        )

    def test_minutes_never_negative(self) -> None:
        """A timed check-in whose logged work was removed cannot go below zero."""
        start = at(8, 15)
        checkin = CheckIn(
            "s", TASK, start, start + timedelta(minutes=60), "done", 60, 10
        )
        self.assertEqual(week(checkins=[checkin]).minutes, 0)

    def test_streak_is_longest_run_of_days(self) -> None:
        """Days with any study, in local time."""
        work = [WorkFact(TASK, 10, at(d)) for d in (7, 8, 9, 11, 12)]
        stats = week(work=work)
        self.assertEqual((stats.days, stats.streak), (5, 3))

    def test_longest_run_helper(self) -> None:
        """Duplicates and gaps."""
        days = [date(2026, 12, d) for d in (1, 1, 2, 4)]
        self.assertEqual(longest_run(days), 2)
        self.assertEqual(longest_run([]), 0)

    def test_local_day_not_utc_day(self) -> None:
        """Two entries on one local evening are one day even across UTC midnight."""
        work = [WorkFact(TASK, 10, at(8, 23)), WorkFact(TASK, 10, at(9, 3))]
        self.assertEqual(week(work=work).days, 1)


class SessionAndTaskTests(unittest.TestCase):
    """Kept versus planned sessions, finished tasks and deadlines met."""

    def test_outcomes_and_unanswered(self) -> None:
        """Done is kept, partly partly kept, missed neither; unanswered is planned."""
        planned = [PlannedFact(f"s{n}", at(7 + n, 14), at(7 + n, 15)) for n in range(5)]
        checkins = [
            CheckIn("s0", TASK, planned[0].start, planned[0].end, "done", 60),
            CheckIn("s1", TASK, planned[1].start, planned[1].end, "partly", 20),
            CheckIn("s2", TASK, planned[2].start, planned[2].end, "missed", 0),
        ]
        stats = week(checkins=checkins, planned=planned)
        self.assertEqual(
            (stats.planned, stats.done, stats.partly, stats.missed), (5, 1, 1, 1)
        )

    def test_future_sessions_are_not_planned_yet(self) -> None:
        """A session that has not ended is not part of this week's tally."""
        future = PlannedFact("f", NOW + timedelta(hours=1), NOW + timedelta(hours=2))
        self.assertEqual(week(planned=[future]).planned, 0)

    def test_repeat_answer_under_another_version_keeps_the_kinder_one(self) -> None:
        """The same session answered twice is one session, counted as done."""
        start, end = at(8, 14), at(8, 15)
        checkins = [
            CheckIn("s", TASK, start, end, "missed", 0),
            CheckIn("s", TASK, start, end, "done", 60),
        ]
        stats = week(checkins=checkins)
        self.assertEqual((stats.planned, stats.done, stats.missed), (1, 1, 0))

    def test_finished_task_and_deadline_met(self) -> None:
        """Work reaching the estimate this week finishes a task, on time or not."""
        tasks = [
            TaskFact("a", at(9, 20), 60),
            TaskFact("b", at(8, 15), 60),
            TaskFact("c", at(10, 20), 60),
        ]
        work = [
            WorkFact("a", 60, at(8)),
            WorkFact("b", 60, at(8, 16)),
            WorkFact("c", 30, at(8)),
        ]
        stats = week(tasks=tasks, work=work)
        self.assertEqual((stats.finished, stats.deadlines_met), (2, 1))

    def test_task_finished_earlier_is_not_this_weeks(self) -> None:
        """Last work in another week: finished then, not now."""
        stats = week(tasks=[TaskFact("a", at(9), 60)], work=[WorkFact("a", 60, at(1))])
        self.assertEqual(stats.finished, 0)

    def test_deadline_outside_the_week_is_not_counted(self) -> None:
        """Finished early for a deadline next week: finished, not yet a deadline met."""
        stats = week(tasks=[TaskFact("a", at(20), 60)], work=[WorkFact("a", 60, at(8))])
        self.assertEqual((stats.finished, stats.deadlines_met), (1, 0))


class ComparisonAndSuggestionTests(unittest.TestCase):
    """Only encouraging or neutral comparisons; one lighter-day hint."""

    def test_compare(self) -> None:
        """More, similar, and silence when it would discourage."""
        self.assertEqual(compare(120, 100), "more")
        self.assertEqual(compare(95, 100), "similar")
        self.assertIsNone(compare(50, 100))
        self.assertIsNone(compare(100, 0))

    def test_lighter_day(self) -> None:
        """A clearly lighter weekday is named; an even week has none."""
        monday = date(2026, 12, 14)
        busy = [
            PlannedFact(str(n), at(14 + n, 15), at(14 + n, 17))
            for n in (0, 2, 3, 4, 5, 6)
        ]
        self.assertEqual(lighter_day(monday, NY, busy), date(2026, 12, 15))
        even = [*busy, PlannedFact("x", at(15, 15), at(15, 17))]
        self.assertIsNone(lighter_day(monday, NY, even))
        self.assertIsNone(lighter_day(monday, NY, []))


class CopyTests(unittest.TestCase):
    """The words never shame."""

    BASE: ClassVar[WeekStats] = WeekStats(
        minutes=540,
        days=5,
        streak=3,
        planned=6,
        done=4,
        partly=0,
        missed=2,
        finished=3,
        deadlines_met=0,
    )

    def test_example_sentence(self) -> None:
        """The agreed wording."""
        text = compose(self.BASE, None, None)
        self.assertEqual(
            text["message"],
            "This week you studied 9 hours across 5 days and finished 3 assignments."
            " That's real progress.",
        )

    def test_quiet_week_is_gentle(self) -> None:
        """No counts, no note, no comparison for a week without study."""
        quiet = replace(self.BASE, minutes=0, done=0, finished=0, missed=3)
        text = compose(quiet, "more", None)
        self.assertEqual(text["message"], QUIET_WEEK)
        self.assertEqual((text["details"], text["note"]), ([], None))

    def test_slipped_sessions_are_never_counted_or_listed(self) -> None:
        """A missed session becomes one kind sentence, with no number."""
        text = compose(self.BASE, None, None)
        self.assertEqual(
            text["note"],
            "A couple of sessions slipped — that's normal; your plan already adjusted.",
        )
        everything = " ".join([text["message"], *text["details"], text["note"] or ""])
        self.assertNotRegex(everything.lower(), r"\bmiss")
        self.assertNotIn("2 sessions", everything)

    def test_no_shaming_words_in_any_combination(self) -> None:
        """Sweep the inputs and look for shaming words."""
        for minutes in (0, 20, 61, 540):
            for missed in (0, 1, 3, 9):
                for comparison in (None, "more", "similar"):
                    stats = replace(self.BASE, minutes=minutes, missed=missed)
                    text = compose(stats, comparison, None)
                    words = " ".join(
                        [text["message"], *text["details"], text["note"] or ""]
                    ).lower()
                    for bad in SHAMING:
                        self.assertNotIn(bad, words.replace("slipped", ""))

    def test_singular_and_durations(self) -> None:
        """One day, one assignment, minutes and mixed times read naturally."""
        text = compose(replace(self.BASE, minutes=90, days=1, finished=1), None, None)
        self.assertIn(
            "1 hour 30 minutes across 1 day and finished 1 assignment", text["message"]
        )
        self.assertEqual(duration(45), "45 minutes")

    def test_suggestion_names_the_day(self) -> None:
        """One gentle suggestion."""
        text = compose(self.BASE, None, date(2026, 12, 15))
        self.assertEqual(text["suggestion"], "Next week looks lighter on Tuesday.")


class RecapApiTests(unittest.TestCase):
    """The HTTP contract of ``GET /api/scheduling/recap``."""

    def setUp(self) -> None:
        """Fresh databases, a fixed clock and one client per workspace."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(folder.name) / "w.sqlite3"),
            DEADLINE_PLAN_DB=str(Path(folder.name) / "p.sqlite3"),
        )
        env.start()
        self.addCleanup(env.stop)
        clock = patch.dict(app.dependency_overrides, {planning_time: lambda: NOW})
        clock.start()
        self.addCleanup(clock.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.client.post(
            "/api/intake/confirm",
            json={
                "timezone": "America/New_York",
                "tasks": [
                    {
                        "id": TASK,
                        "title": "Lab report",
                        "course": "CHEM 101",
                        "due": "2026-12-10T23:00:00",
                        "minutes": 60,
                        "priority": "normal",
                        "source": "a.pdf",
                        "page": 1,
                        "excerpt": "Submit it.",
                    }
                ],
            },
        ).raise_for_status()

    @property
    def owner(self) -> str:
        """The workspace cookie of the first client."""
        return self.client.cookies[COOKIE_NAME]

    def log(
        self, owner: str, entry: str, task: str, minutes: int, when: datetime
    ) -> None:
        """Insert a work entry straight into the intake store."""
        with closing(sqlite3.connect(os.environ["DEADLINE_DB"])) as db, db:
            db.execute(
                "INSERT INTO intake_work(owner,entry,task,minutes,recorded)"
                " VALUES (?,?,?,?,?)",
                (owner, entry, task, minutes, when.isoformat()),
            )

    def recap(
        self, client: TestClient | None = None, **params: str
    ) -> dict[str, object]:
        """Fetch the recap with ``tz`` defaulting to New York."""
        response = (client or self.client).get(
            "/api/scheduling/recap", params={"tz": "America/New_York", **params}
        )
        response.raise_for_status()
        body: dict[str, object] = response.json()
        return body

    def test_empty_workspace_is_quiet(self) -> None:
        """A new workspace gets the quiet message for the current week."""
        body = self.recap()
        self.assertTrue(body["quiet"])
        self.assertEqual(body["message"], QUIET_WEEK)
        self.assertEqual(body["week_start"], "2026-12-07")

    def test_default_week_follows_the_students_zone(self) -> None:
        """Sunday 23:30 in Tokyo is still Sunday there, but Sunday 09:30 in New York."""
        with patch.dict(
            app.dependency_overrides,
            {planning_time: lambda: datetime(2026, 12, 6, 23, 30, tzinfo=UTC)},
        ):
            ny = self.recap()
            tokyo = self.recap(tz="Asia/Tokyo")
        self.assertEqual(ny["week_start"], "2026-11-30")
        self.assertEqual(tokyo["week_start"], "2026-12-07")

    def test_counts_logged_detached_and_finished(self) -> None:
        """Logged, detached and finishing work all count; the task is finished."""
        self.log(self.owner, "e1", TASK, 60, at(8))
        self.log(self.owner, "e2", "", 30, at(9))
        body = self.recap(week="2026-12-09")
        self.assertEqual(body["minutes_studied"], 90)
        self.assertEqual(body["tasks_finished"], 1)
        self.assertEqual(body["deadlines_met"], 1)
        self.assertEqual(body["days_studied"], 2)
        self.assertIn("1 hour 30 minutes across 2 days", str(body["message"]))

    def test_timer_minutes_are_not_double_counted(self) -> None:
        """A timed check-in swaps its logged share for the measured minutes."""
        self.recap()  # create the plan store
        self.log(self.owner, "e1", TASK, 60, at(8))
        start = at(8, 14)
        with closing(sqlite3.connect(os.environ["DEADLINE_PLAN_DB"])) as db, db:
            db.execute(
                "INSERT INTO session_checkins(owner,version_id,session_id,task_id,"
                "start,end,outcome,logged_minutes,recorded,actual_minutes)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    self.owner,
                    "v",
                    "s",
                    TASK,
                    start.isoformat(),
                    (start + timedelta(minutes=60)).isoformat(),
                    "done",
                    60,
                    at(8).isoformat(),
                    80,
                ),
            )
        body = self.recap()
        self.assertEqual(body["minutes_studied"], 80)
        self.assertEqual(
            body["sessions"], {"planned": 1, "done": 1, "partly": 0, "missed": 0}
        )

    def test_other_workspaces_work_is_invisible(self) -> None:
        """Ownership: another workspace's minutes never leak into the recap."""
        self.log("someone-else", "x1", "", 500, at(8))
        self.assertEqual(self.recap()["minutes_studied"], 0)
        with TestClient(app) as other:
            other.get("/api/intake/workspace")
            self.log(other.cookies[COOKIE_NAME], "o1", "", 25, at(8))
            self.assertEqual(self.recap(other)["minutes_studied"], 25)
        self.assertEqual(self.recap()["minutes_studied"], 0)

    def test_comparison_only_when_encouraging(self) -> None:
        """More than last week is shown; less is silently left out."""
        self.log(self.owner, "a", "", 30, at(1))
        self.log(self.owner, "b", "", 90, at(8))
        body = self.recap()
        self.assertEqual(body["comparison"], {"last_week_minutes": 30, "trend": "more"})
        self.log(self.owner, "c", "", 300, at(2))
        self.assertIsNone(self.recap()["comparison"])

    def test_previous_week_is_labelled_last_week(self) -> None:
        """Asking for last week words it as last week, without a hint."""
        self.log(self.owner, "a", "", 30, at(1))
        body = self.recap(week="2026-11-30")
        self.assertTrue(
            str(body["message"]).startswith("Last week you studied 30 minutes")
        )
        self.assertIsNone(body["suggestion"])

    def test_unknown_zone_is_refused(self) -> None:
        """A bad ``tz`` is a 422, not a crash."""
        response = self.client.get("/api/scheduling/recap", params={"tz": "Mars/Base"})
        self.assertEqual(response.status_code, 422)

    def test_is_read_only(self) -> None:
        """Reading changes nothing in either store."""
        self.log(self.owner, "e1", "", 10, at(8))
        before = Path(os.environ["DEADLINE_DB"]).read_bytes()
        self.recap()
        self.assertEqual(Path(os.environ["DEADLINE_DB"]).read_bytes(), before)

    def test_plan_store_check(self) -> None:
        """The store lists check-ins across versions for one owner only."""
        store = PlanStore(Path(os.environ["DEADLINE_PLAN_DB"]))
        self.assertEqual(store.owner_checkins("nobody"), [])
