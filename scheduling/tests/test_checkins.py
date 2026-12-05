"""Session check-ins: one tap after a planned session to say how it went.

Covers the HTTP contract (``POST /api/scheduling/versions/{id}/checkins``), the
work each outcome logs, idempotency per session and approved version, the
restore payload, behaviour for superseded versions and workspace deletion.
"""

import os
import sqlite3
import tempfile
import unittest
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Self
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from httpx2 import Response

from intake.api import COOKIE_NAME, check_recorded, log_work_capped
from scheduling.api import EARLY_CHECK_IN, app, planning_time
from scheduling.checkins import (
    CheckIn,
    session_blocks,
    session_id_for,
    split_by_local_day,
)
from scheduling.models import Session
from scheduling.plan_store import PlanStore

ZONE = "America/New_York"
# 09:00 local time on the first planning day.
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
# Two days later every session of a plan due on Nov 27 has ended.
LATER = NOW + timedelta(days=3)
PREVIEW = {"start_date": "2026-11-25", "timezone": ZONE}
TASK_ID = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
OTHER_ID = "43c1c4f4-5bd4-44a0-abfa-795e77d78002"
ROUTE = "/api/scheduling/versions/{}/checkins"
WORKSPACE = "/api/intake/workspace"


def assignment(task_id: str = TASK_ID, minutes: int = 120) -> dict[str, str | int]:
    """Build one intake confirmation payload due well after the first sessions."""
    return {
        "id": task_id,
        "title": "Lab report",
        "course": "CHEM 101",
        "due": "2026-11-27T23:00:00",
        "minutes": minutes,
        "priority": "normal",
        "source": "assignment.pdf",
        "page": 1,
        "excerpt": "Submit it.",
    }


def logged_minutes(owner: str, task_id: str | None = None) -> int:
    """Sum minutes logged (for one task, or all) straight from the intake store."""
    with closing(sqlite3.connect(os.environ["DEADLINE_DB"])) as db:
        (total,) = db.execute(
            "SELECT COALESCE(SUM(minutes), 0) FROM intake_work"
            " WHERE owner = ? AND (? IS NULL OR task = ?)",
            (owner, task_id, task_id),
        ).fetchone()
    return int(total)


class CheckInHarness(unittest.TestCase):
    """A combined app with an approved plan and a movable server clock."""

    def setUp(self) -> None:
        """Create fresh databases and approve a plan at ``NOW``."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(folder.name) / "workspace.sqlite3"),
            DEADLINE_PLAN_DB=str(Path(folder.name) / "plans.sqlite3"),
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.clock = [NOW]
        clock = patch.dict(
            app.dependency_overrides, {planning_time: lambda: self.clock[0]}
        )
        clock.start()
        self.addCleanup(clock.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.client.post(
            "/api/intake/confirm",
            json={
                "timezone": ZONE,
                "tasks": [assignment(), assignment(OTHER_ID, 60)],
            },
        ).raise_for_status()
        self.version, self.sessions = self.approved_plan()

    @property
    def owner(self) -> str:
        """Return the workspace cookie issued to this client."""
        return self.client.cookies[COOKIE_NAME]

    def approved_plan(self) -> tuple[str, list[dict[str, str]]]:
        """Draft and approve a plan, returning its id and session JSON."""
        draft = self.client.post("/api/scheduling/preview", json=PREVIEW)
        draft.raise_for_status()
        body = draft.json()
        version = str(body["version_id"])
        self.client.post(
            f"/api/scheduling/versions/{version}/approve"
        ).raise_for_status()
        return version, list(body["result"]["sessions"])

    def block(self, index: int = 0) -> Session:
        """Return one merged session block of the approved plan."""
        return session_blocks(self.block_list())[index]

    def check_in(
        self,
        outcome: str,
        minutes: int | None = None,
        *,
        index: int = 0,
        version: str | None = None,
        actual: int | None = None,
    ) -> Response:
        """Post a check-in for one block after every session has ended.

        ``actual`` is the focus timer's real minutes, sent as ``actual_minutes``.
        """
        self.clock[0] = LATER
        block = self.block(index)
        body: dict[str, Any] = {
            "task_id": block.task_id,
            "start": block.start.isoformat(),
            "outcome": outcome,
        }
        if minutes is not None:
            body["minutes"] = minutes
        if actual is not None:
            body["actual_minutes"] = actual
        return self.client.post(ROUTE.format(version or self.version), json=body)

    def length(self, index: int = 0) -> int:
        """Minutes in one merged session block."""
        block = self.block(index)
        return int((block.end - block.start).total_seconds() // 60)

    def blocks_of(self, task_id: str) -> list[int]:
        """Indexes of the merged blocks that belong to ``task_id``."""
        blocks = session_blocks(self.block_list())
        return [i for i, block in enumerate(blocks) if block.task_id == task_id]

    def block_list(self) -> list[Session]:
        """The approved plan's sessions as ``Session`` objects."""
        return [
            Session(
                s["task_id"],
                datetime.fromisoformat(s["start"]),
                datetime.fromisoformat(s["end"]),
            )
            for s in self.sessions
        ]


class CheckInTests(CheckInHarness):
    """What each outcome records and logs."""

    def test_done_logs_the_whole_session(self) -> None:
        """Done logs the block's minutes as completed work."""
        block = self.block()
        length = int((block.end - block.start).total_seconds() // 60)
        response = self.check_in("done")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["outcome"], "done")
        self.assertEqual(body["logged_minutes"], length)
        self.assertFalse(body["already_recorded"])
        self.assertEqual(logged_minutes(self.owner), length)

    def test_partly_logs_the_chosen_minutes(self) -> None:
        """Partly logs only the minutes the student picked."""
        response = self.check_in("partly", 15)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["logged_minutes"], 15)
        self.assertEqual(logged_minutes(self.owner), 15)

    def test_missed_logs_nothing_but_is_recorded(self) -> None:
        """Missed writes no work yet still records the check-in."""
        response = self.check_in("missed")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["logged_minutes"], 0)
        self.assertEqual(logged_minutes(self.owner), 0)
        latest = self.client.get("/api/scheduling/versions/latest-approved").json()
        recorded = latest["plan"]["checkins"]
        self.assertEqual([c["outcome"] for c in recorded], ["missed"])

    def test_partly_needs_minutes_within_the_session(self) -> None:
        """Partly without minutes, or with more than the session, is refused."""
        self.assertEqual(self.check_in("partly").status_code, 422)
        self.assertEqual(self.check_in("partly", 0).status_code, 422)
        self.assertEqual(self.check_in("partly", 24 * 60).status_code, 422)
        self.assertEqual(self.check_in("missed", 15).status_code, 422)
        self.assertEqual(self.check_in("done", 15).status_code, 422)
        self.assertEqual(logged_minutes(self.owner), 0)

    def test_repeating_a_check_in_changes_nothing(self) -> None:
        """A retry, even with another outcome, returns the first answer."""
        first = self.check_in("partly", 15).json()
        again = self.check_in("done").json()
        self.assertTrue(again["already_recorded"])
        self.assertEqual(again["outcome"], "partly")
        self.assertEqual(again["logged_minutes"], first["logged_minutes"])
        self.assertEqual(logged_minutes(self.owner), 15)

    def test_each_session_has_its_own_check_in(self) -> None:
        """Different sessions of one plan are independent."""
        self.assertFalse(self.check_in("missed", index=0).json()["already_recorded"])
        self.assertFalse(self.check_in("missed", index=1).json()["already_recorded"])

    def test_work_never_exceeds_the_estimate(self) -> None:
        """Logging stops at the assignment's remaining minutes."""
        task_id = self.block().task_id
        estimate = 120 if task_id == TASK_ID else 60
        self.client.post(
            f"/api/intake/tasks/{task_id}/work",
            json={
                "entry_id": "9b2d6f94-2f4d-4b4f-8a6d-1c5f1a1d0001",
                "minutes": estimate,
            },
        ).raise_for_status()
        response = self.check_in("done")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["logged_minutes"], 0)
        self.assertEqual(logged_minutes(self.owner, task_id), estimate)

    def test_done_keeps_the_approved_plan_current(self) -> None:
        """Doing the work as planned does not make the plan look stale."""
        self.check_in("done").raise_for_status()
        latest = self.client.get("/api/scheduling/versions/latest-approved").json()
        self.assertFalse(latest["plan"]["inputs_changed"])

    def test_missed_marks_the_plan_for_a_refresh_and_blocks_download(self) -> None:
        """A missed session logs nothing, yet the approval is no longer current."""
        self.check_in("missed").raise_for_status()
        latest = self.client.get("/api/scheduling/versions/latest-approved").json()
        self.assertTrue(latest["plan"]["inputs_changed"])
        download = self.client.get(
            f"/api/scheduling/versions/{self.version}/calendar.ics"
        )
        self.assertEqual(download.status_code, 409)

    def test_partly_marks_the_plan_for_a_refresh(self) -> None:
        """Less work than planned means the plan should be refreshed."""
        self.check_in("partly", 15).raise_for_status()
        latest = self.client.get("/api/scheduling/versions/latest-approved").json()
        self.assertTrue(latest["plan"]["inputs_changed"])


class TimedCheckInTests(CheckInHarness):
    """Check-ins from the focus timer carry the real minutes beside the capped ones."""

    def test_timed_done_keeps_real_minutes_beside_capped_progress(self) -> None:
        """An overrun is remembered, while progress stays the session's length."""
        length = self.length()
        response = self.check_in("done", actual=length + 25)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["logged_minutes"], length)
        self.assertEqual(body["actual_minutes"], length + 25)
        self.assertEqual(logged_minutes(self.owner), length)
        latest = self.client.get("/api/scheduling/versions/latest-approved").json()
        (stored,) = latest["plan"]["checkins"]
        self.assertEqual(stored["actual_minutes"], length + 25)
        # Doing the planned work, however long it took, keeps the plan current.
        self.assertFalse(latest["plan"]["inputs_changed"])

    def test_timed_partly_logs_the_chosen_minutes_only(self) -> None:
        """Partly logs the chosen progress; the timer's minutes are kept apart."""
        response = self.check_in("partly", 15, actual=40)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["logged_minutes"], 15)
        self.assertEqual(response.json()["actual_minutes"], 40)
        self.assertEqual(logged_minutes(self.owner), 15)

    def test_untimed_check_ins_have_no_real_minutes(self) -> None:
        """Without a timer nothing new is stored."""
        response = self.check_in("done")
        self.assertIsNone(response.json()["actual_minutes"])

    def test_real_minutes_are_validated(self) -> None:
        """Real minutes are positive, at most a day, and never for a missed session."""
        self.assertEqual(self.check_in("missed", actual=20).status_code, 422)
        self.assertEqual(self.check_in("done", actual=0).status_code, 422)
        self.assertEqual(self.check_in("done", actual=24 * 60 + 1).status_code, 422)
        self.assertEqual(logged_minutes(self.owner), 0)
        self.assertEqual(self.check_in("done", actual=24 * 60).status_code, 200)

    def test_retry_keeps_the_first_real_minutes(self) -> None:
        """Idempotent: a repeat tap with other real minutes changes nothing."""
        length = self.length()
        first = self.check_in("done", actual=length + 10).json()
        again = self.check_in("done", actual=5).json()
        self.assertTrue(again["already_recorded"])
        self.assertEqual(again["actual_minutes"], first["actual_minutes"])
        self.assertEqual(logged_minutes(self.owner), length)

    def test_a_started_session_can_be_checked_in_early(self) -> None:
        """Saying "I'm done" mid-session is accepted and logged once."""
        block = self.block()
        self.clock[0] = block.start + timedelta(minutes=20)
        response = self.client.post(
            ROUTE.format(self.version),
            json={
                "task_id": block.task_id,
                "start": block.start.isoformat(),
                "outcome": "done",
                "actual_minutes": 20,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["logged_minutes"], self.length())
        self.assertTrue(self.check_in("done").json()["already_recorded"])

    def test_a_session_started_a_little_early_can_be_checked_in(self) -> None:
        """Starting the timer just before the planned start still checks in."""
        block = self.block()
        self.clock[0] = block.start - EARLY_CHECK_IN
        response = self.client.post(
            ROUTE.format(self.version),
            json={
                "task_id": block.task_id,
                "start": block.start.isoformat(),
                "outcome": "partly",
                "minutes": 10,
                "actual_minutes": 10,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(logged_minutes(self.owner), 10)

    def test_real_minutes_teach_the_pace_in_both_directions(self) -> None:
        """Finished tasks sample the timer's minutes, not the capped ones."""
        store = PlanStore(Path(os.environ["DEADLINE_PLAN_DB"]))
        slow = self.blocks_of(OTHER_ID)
        quick = self.blocks_of(TASK_ID)
        for index in slow:
            self.check_in("done", index=index, actual=self.length(index) + 15)
        for index in quick:
            self.check_in("done", index=index, actual=self.length(index) // 2)
        self.client.get("/api/scheduling/pace").raise_for_status()
        samples = {(s.estimated, s.actual) for s in store.pace_samples(self.owner)}
        halves = sum(self.length(i) // 2 for i in quick)
        self.assertEqual(samples, {(60, 60 + 15 * len(slow)), (120, halves)})

    def test_a_timer_left_running_counts_as_twice_the_session(self) -> None:
        """A whole day on the clock is stored as sent but bounded for pace."""
        store = PlanStore(Path(os.environ["DEADLINE_PLAN_DB"]))
        for index in self.blocks_of(OTHER_ID):
            response = self.check_in("done", index=index, actual=24 * 60)
            self.assertEqual(response.json()["actual_minutes"], 24 * 60)
        self.client.get("/api/scheduling/pace").raise_for_status()
        (sample,) = store.pace_samples(self.owner)
        self.assertEqual((sample.estimated, sample.actual), (60, 120))


class CheckInRulesTests(CheckInHarness):
    """When a check-in is refused or treated specially."""

    def test_a_session_that_has_not_started_is_refused(self) -> None:
        """A check-in is refused until shortly before the session starts.

        The focus timer may start up to ``EARLY_CHECK_IN`` early and its "I'm
        done" can come before the planned end; the "How did it go?" list
        still waits for the end.
        """
        block = self.block()
        self.clock[0] = block.start - EARLY_CHECK_IN - timedelta(minutes=1)
        response = self.client.post(
            ROUTE.format(self.version),
            json={
                "task_id": block.task_id,
                "start": block.start.isoformat(),
                "outcome": "done",
            },
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(logged_minutes(self.owner), 0)

    def test_start_without_a_time_zone_is_a_422(self) -> None:
        """A naive timestamp is a validation error, not a server error."""
        self.clock[0] = LATER
        response = self.client.post(
            ROUTE.format(self.version),
            json={
                "task_id": self.block().task_id,
                "start": "2026-11-25T14:00:00",
                "outcome": "missed",
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_unknown_session_and_version(self) -> None:
        """A session the plan never had, or a foreign version, is not found."""
        self.clock[0] = LATER
        # The start of one of the other task's blocks, never one of OTHER_ID's.
        start = next(s["start"] for s in self.sessions if s["task_id"] == TASK_ID)
        body = {"task_id": OTHER_ID, "start": start, "outcome": "missed"}
        self.assertEqual(
            self.client.post(ROUTE.format(self.version), json=body).status_code, 422
        )
        self.assertEqual(
            self.client.post(ROUTE.format("nope"), json=body).status_code, 404
        )

    def test_unapproved_draft_is_refused(self) -> None:
        """Only approved plans are checked in against."""
        self.clock[0] = NOW
        draft = self.client.post("/api/scheduling/preview", json=PREVIEW).json()
        block = draft["result"]["sessions"][0]
        self.clock[0] = LATER
        response = self.client.post(
            ROUTE.format(draft["version_id"]),
            json={
                "task_id": block["task_id"],
                "start": block["start"],
                "outcome": "done",
            },
        )
        self.assertEqual(response.status_code, 409)

    def test_check_in_on_an_older_approved_version_logs_the_work(self) -> None:
        """Documented choice: real work is logged, but no replan is offered."""
        old_version = self.version
        self.clock[0] = NOW
        newer, _ = self.approved_plan()
        self.assertNotEqual(newer, old_version)
        response = self.check_in("partly", 15, version=old_version)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["superseded"])
        self.assertEqual(body["logged_minutes"], 15)
        self.assertEqual(logged_minutes(self.owner), 15)

    def test_check_ins_are_private_to_the_workspace(self) -> None:
        """Another browser cannot check in on this workspace's plan."""
        block = self.block()
        self.clock[0] = LATER
        with TestClient(app) as other:
            response = other.post(
                ROUTE.format(self.version),
                json={
                    "task_id": block.task_id,
                    "start": block.start.isoformat(),
                    "outcome": "done",
                },
            )
        self.assertEqual(response.status_code, 404)


class CheckInDayTests(CheckInHarness):
    """Check-ins charge the session's own local day, not the day of the tap."""

    AFTER_MIDNIGHT = datetime(2026, 11, 26, 5, 30, tzinfo=UTC)  # 00:30 local

    def setUp(self) -> None:
        """Make intake's wall clock read the harness clock, as a real tap would."""
        super().setUp()
        clock = self.clock

        class Frozen(datetime):
            """A ``datetime`` whose ``now`` follows the movable server clock."""

            @classmethod
            def now(cls, tz: tzinfo | None = None) -> Self:
                """Return the harness clock in ``tz`` (or UTC)."""
                return cls.fromtimestamp(clock[0].timestamp(), tz or UTC)

        frozen = patch("intake.api.datetime", Frozen)
        frozen.start()
        self.addCleanup(frozen.stop)

    def check_in_after_midnight(self) -> Response:
        """Check in on the 60-minute session of Nov 25 at 00:30 local on Nov 26."""
        self.clock[0] = self.AFTER_MIDNIGHT
        block = self.block(1)
        return self.client.post(
            ROUTE.format(self.version),
            json={
                "task_id": block.task_id,
                "start": block.start.isoformat(),
                "outcome": "done",
            },
        )

    def test_late_check_in_is_stamped_with_the_session_start(self) -> None:
        """The work entry is recorded at the session's start, not at the tap."""
        self.assertEqual(self.check_in_after_midnight().status_code, 200)
        with closing(sqlite3.connect(os.environ["DEADLINE_DB"])) as db:
            (recorded,) = db.execute(
                "SELECT recorded FROM intake_work WHERE owner = ?", (self.owner,)
            ).fetchone()
        self.assertEqual(datetime.fromisoformat(recorded), self.block(1).start)

    def test_replan_keeps_todays_daily_limit_untouched(self) -> None:
        """Last night's session must not eat today's capacity at replan."""
        self.client.put(
            "/api/scheduling/constraints", json={"daily_max_minutes": 60, "blocked": []}
        ).raise_for_status()
        self.assertEqual(self.check_in_after_midnight().status_code, 200)
        # 60 of 180 minutes are done, so 120 remain for Nov 26 and 27 at
        # 60 a day: feasible only when Nov 26 keeps its full 60 minutes.
        replan = self.client.post(
            f"/api/scheduling/versions/{self.version}/replan",
            json={"start_date": "2026-11-26", "timezone": ZONE},
        )
        self.assertEqual(replan.status_code, 200, replan.text)
        result = replan.json()["result"]
        self.assertEqual(result["status"], "feasible", result)
        today = sum(
            (
                datetime.fromisoformat(s["end"]) - datetime.fromisoformat(s["start"])
            ).total_seconds()
            / 60
            for s in result["sessions"]
            if datetime.fromisoformat(s["start"]).astimezone(ZoneInfo(ZONE)).day == 26
        )
        self.assertEqual(today, 60)

    def test_log_work_capped_rejects_bad_stamps(self) -> None:
        """A naive stamp, or one outside the session window, is refused."""
        block = self.block()
        window = (block.start, block.end)
        naive = block.start.replace(tzinfo=None)
        with self.assertRaises(ValueError):
            log_work_capped(self.owner, TASK_ID, "e1", 30, naive)
        with self.assertRaises(ValueError):
            check_recorded(naive, window)
        with self.assertRaises(ValueError):
            check_recorded(block.start - timedelta(days=1), window)
        check_recorded(block.start, window)
        self.assertEqual(logged_minutes(self.owner), 0)

    def test_extreme_start_is_a_422_not_a_500(self) -> None:
        """A year-1 start overflows UTC conversion; it is a validation error."""
        self.clock[0] = LATER
        response = self.client.post(
            ROUTE.format(self.version),
            json={
                "task_id": self.block().task_id,
                "start": "0001-01-01T00:00:00+05:00",
                "outcome": "missed",
            },
        )
        self.assertEqual(response.status_code, 422)


class CheckInDeleteTests(CheckInHarness):
    """Delete all my data covers check-ins."""

    def count(self) -> int:
        """Count this owner's check-in rows in the scheduling store."""
        with closing(sqlite3.connect(os.environ["DEADLINE_PLAN_DB"])) as db:
            (total,) = db.execute(
                "SELECT COUNT(*) FROM session_checkins WHERE owner = ?",
                (self.owner,),
            ).fetchone()
        return int(total)

    def test_delete_workspace_removes_check_ins(self) -> None:
        """Check-ins go with the plans and logged work."""
        self.check_in("missed").raise_for_status()
        owner = self.owner
        self.assertEqual(self.count(), 1)
        self.client.delete(
            WORKSPACE, headers={"X-Requested-With": "deadline-rescue"}
        ).raise_for_status()
        with closing(sqlite3.connect(os.environ["DEADLINE_PLAN_DB"])) as db:
            (left,) = db.execute(
                "SELECT COUNT(*) FROM session_checkins WHERE owner = ?", (owner,)
            ).fetchone()
        self.assertEqual(left, 0)


class CheckInDeletedWorkspaceTests(CheckInHarness):
    """A check-in that loses the race with "Delete all my data" is refused."""

    def test_no_row_is_written_for_a_deleted_version(self) -> None:
        """The version is rechecked under the write lock, before logging work."""
        block = self.block()
        store = PlanStore(Path(os.environ["DEADLINE_PLAN_DB"]))
        owner = self.owner
        store.delete_owner(owner)
        logged: list[int] = []

        def log_work() -> int:
            logged.append(1)
            return 30

        checkin = CheckIn(
            session_id_for(block.task_id, block.start),
            block.task_id,
            block.start,
            block.end,
            "done",
            0,
        )
        with self.assertRaises(LookupError):
            store.record_checkin(
                owner,
                self.version,
                checkin,
                log_work=log_work,
                recorded_at=LATER,
            )
        self.assertEqual(logged, [])
        self.assertEqual(store.checkins(owner, self.version), [])


class SessionIdTests(unittest.TestCase):
    """Block merging and identity are stable."""

    def test_back_to_back_blocks_merge_and_ids_are_utc(self) -> None:
        """Contiguous 30-minute blocks of a task are one session."""
        half = timedelta(minutes=30)
        sessions = [
            Session("a", NOW, NOW + half),
            Session("a", NOW + half, NOW + 2 * half),
            Session("a", NOW + 3 * half, NOW + 4 * half),
        ]
        blocks = session_blocks(sessions)
        self.assertEqual((blocks[0].start, blocks[0].end), (NOW, NOW + 2 * half))
        self.assertEqual(len(blocks), 2)
        self.assertEqual(session_id_for("a", NOW), "a@20261125T140000Z")


if __name__ == "__main__":
    unittest.main()


class SplitByLocalDayTests(unittest.TestCase):
    """Minutes of a session are shared among the local days it covers."""

    def split(
        self, start: datetime, minutes: int, zone: str = ZONE
    ) -> list[tuple[str, int]]:
        """Return (local start time, minutes) pairs for the pieces."""
        tz = ZoneInfo(zone)
        return [
            (at.astimezone(tz).isoformat(timespec="minutes"), n)
            for at, n in split_by_local_day(start, minutes, zone)
        ]

    def test_session_inside_one_day_is_one_piece(self) -> None:
        """No midnight crossed: a single piece stamped at the start."""
        start = datetime(2026, 11, 25, 15, tzinfo=UTC)
        self.assertEqual(self.split(start, 60), [("2026-11-25T10:00-05:00", 60)])

    def test_session_across_midnight_is_split(self) -> None:
        """23:30 to 00:30 local puts 30 minutes on each day."""
        start = datetime(2026, 11, 26, 4, 30, tzinfo=UTC)
        self.assertEqual(
            self.split(start, 60),
            [("2026-11-25T23:30-05:00", 30), ("2026-11-26T00:00-05:00", 30)],
        )

    def test_partial_minutes_fill_from_the_start(self) -> None:
        """A partly-done session counts its minutes from the session start."""
        start = datetime(2026, 11, 26, 4, 30, tzinfo=UTC)
        self.assertEqual(self.split(start, 20), [("2026-11-25T23:30-05:00", 20)])
        self.assertEqual(
            self.split(start, 45),
            [("2026-11-25T23:30-05:00", 30), ("2026-11-26T00:00-05:00", 15)],
        )

    def test_midnight_follows_the_zone_across_dst(self) -> None:
        """On the fall-back night the local day is 25 hours long."""
        # Clocks fell back on Nov 1; local midnight of Nov 2 is 05:00Z (EST).
        start = datetime(2026, 11, 2, 4, 30, tzinfo=UTC)  # 23:30 EST Nov 1
        self.assertEqual(
            self.split(start, 60),
            [("2026-11-01T23:30-05:00", 30), ("2026-11-02T00:00-05:00", 30)],
        )
        # The night before the change is still on daylight time (EDT).
        early = datetime(2026, 11, 1, 3, 30, tzinfo=UTC)  # 23:30 EDT Oct 31
        self.assertEqual(
            self.split(early, 60),
            [("2026-10-31T23:30-04:00", 30), ("2026-11-01T00:00-04:00", 30)],
        )

    def test_skipped_local_midnight_does_not_fail(self) -> None:
        """Santiago skips midnight on 2026-09-06; the split still terminates."""
        start = datetime(2026, 9, 6, 3, 30, tzinfo=UTC)  # 23:30 local, Sep 5
        pieces = split_by_local_day(start, 120, "America/Santiago")
        self.assertEqual(sum(minutes for _, minutes in pieces), 120)
        self.assertEqual(pieces[0][0], start)

    def test_zero_minutes_is_nothing(self) -> None:
        """A missed session logs no pieces."""
        self.assertEqual(split_by_local_day(NOW, 0, ZONE), [])


class CheckInAcrossMidnightTests(CheckInHarness):
    """A session that spans local midnight is charged to both of its days."""

    def crossing_check_in(self, outcome: str, minutes: int | None = None) -> Response:
        """Check in on a 23:30-00:30 session (local) of the first task."""
        start = datetime(2026, 11, 26, 4, 30, tzinfo=UTC)
        block = Session(self.block(0).task_id, start, start + timedelta(hours=1))
        self.clock[0] = LATER
        body: dict[str, str | int] = {
            "task_id": block.task_id,
            "start": start.isoformat(),
            "outcome": outcome,
        }
        if minutes is not None:
            body["minutes"] = minutes
        with patch("scheduling.api.session_blocks", return_value=[block]):
            return self.client.post(ROUTE.format(self.version), json=body)

    def stamps(self) -> list[tuple[str, int]]:
        """Return (recorded, minutes) of every stored work entry, oldest first."""
        with closing(sqlite3.connect(os.environ["DEADLINE_DB"])) as db:
            rows = db.execute(
                "SELECT recorded, minutes FROM intake_work WHERE owner = ?"
                " ORDER BY recorded",
                (self.owner,),
            ).fetchall()
        return [(r, int(m)) for r, m in rows]

    def test_done_is_split_across_both_days(self) -> None:
        """30 minutes land on each local day and the receipt totals them."""
        res = self.crossing_check_in("done")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["logged_minutes"], 60)
        self.assertEqual(
            self.stamps(),
            [("2026-11-26T04:30:00+00:00", 30), ("2026-11-26T05:00:00+00:00", 30)],
        )

    def test_retry_does_not_log_twice(self) -> None:
        """A repeated check-in leaves the entries and total unchanged."""
        self.crossing_check_in("done")
        again = self.crossing_check_in("done")
        self.assertEqual(again.json()["logged_minutes"], 60)
        self.assertEqual(len(self.stamps()), 2)

    def test_interrupted_whole_session_entry_is_kept_not_doubled(self) -> None:
        """A whole-session entry left by the old release is not added to again."""
        start = datetime(2026, 11, 26, 4, 30, tzinfo=UTC)
        task_id = self.block(0).task_id
        session_id = session_id_for(task_id, start)
        legacy = str(
            uuid5(NAMESPACE_URL, f"checkin:{self.owner}:{self.version}:{session_id}")
        )
        log_work_capped(self.owner, task_id, legacy, 60, recorded=start)
        res = self.crossing_check_in("done")
        self.assertEqual(res.json()["logged_minutes"], 60)
        self.assertEqual(self.stamps(), [("2026-11-26T04:30:00+00:00", 60)])

    def stopped_after_logging(self, outcome: str, minutes: int | None) -> None:
        """Check in, but stop after the work is logged, before the check-in is saved."""

        def stop(*_args: object, log_work: Callable[[], int], **_rest: object) -> int:
            """Log the work, then fail as a stopped process would."""
            log_work()
            raise RuntimeError("stopped")

        with (
            patch.object(PlanStore, "record_checkin", stop),
            self.assertRaises(RuntimeError),
        ):
            self.crossing_check_in(outcome, minutes)

    def test_retry_with_other_minutes_logs_each_day_once(self) -> None:
        """Each local day keeps its first logged share, whatever the retry says."""
        cases = (
            # (first outcome, its minutes, retry minutes, minutes per day)
            ("partly", 45, 20, [30, 15]),
            ("partly", 20, 45, [20, 15]),
            ("done", None, 10, [30, 30]),
        )
        for outcome, first, retry, per_day in cases:
            with self.subTest(first=first or outcome, retry=retry):
                self.setUp()
                self.stopped_after_logging(outcome, first)
                res = self.crossing_check_in("partly", retry)
                self.assertEqual(res.status_code, 200, res.text)
                self.assertEqual([m for _, m in self.stamps()], per_day)
                self.assertEqual(res.json()["logged_minutes"], sum(per_day))

    def test_partly_done_fills_from_the_start(self) -> None:
        """45 minutes are 30 before midnight and 15 after."""
        res = self.crossing_check_in("partly", 45)
        self.assertEqual(res.json()["logged_minutes"], 45)
        self.assertEqual([m for _, m in self.stamps()], [30, 15])
