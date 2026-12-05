"""Task cap, bulk "clear finished", write-lock concurrency and capped logging.

Time is frozen through ``intake.api.utc_now`` so "future" and "past due" do not
depend on the wall clock.
"""

import os
import sqlite3
import tempfile
import unittest
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any, Literal
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx2 import Response

from intake import api
from intake.api import COOKIE_NAME, MAX_TASKS, app, log_work_capped

BASE = "/api/intake"
NY = "America/New_York"
NOW = datetime(2026, 12, 3, 17, tzinfo=UTC)
FUTURE = "2026-12-10T17:00"
PAST = "2026-11-20T17:00"
CSRF = {"X-Requested-With": "deadline-rescue"}
THREADS = 8


def task(**overrides: object) -> dict[str, Any]:
    """Return a confirmable task due next week, with optional overrides."""
    base: dict[str, Any] = {
        "id": str(uuid4()),
        "title": "Problem Set",
        "course": "COMS W4111",
        "due": FUTURE,
        "minutes": 60,
        "priority": "normal",
        "source": "Manual entry",
        "page": 1,
        "excerpt": "",
    }
    base.update(overrides)
    return base


class StorageCase(unittest.TestCase):
    """A throwaway database, a frozen clock and helpers to drive the API."""

    def setUp(self) -> None:
        """Create the database and one signed-in browser."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "data.db"
        for patcher in (
            patch.dict(os.environ, DEADLINE_DB=str(self.db)),
            patch.object(api, "utc_now", lambda: NOW),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(app)
        self.client.get(BASE + "/workspace")  # Issues the workspace cookie.
        self.owner = self.client.cookies[COOKIE_NAME]

    def browser(self) -> TestClient:
        """Return a new client signed in to the same workspace."""
        other = TestClient(app)
        other.cookies.set(COOKIE_NAME, self.owner)
        return other

    def confirm(
        self, *tasks: dict[str, Any], client: TestClient | None = None
    ) -> Response:
        """Confirm ``tasks`` in this workspace."""
        res: Response = (client or self.client).post(
            BASE + "/confirm", json={"timezone": NY, "tasks": list(tasks)}
        )
        return res

    def log(
        self, item: dict[str, Any], minutes: int, entry: str | None = None
    ) -> Response:
        """Log ``minutes`` of work on ``item``."""
        res: Response = self.client.post(
            f"{BASE}/tasks/{item['id']}/work",
            json={"entry_id": entry or str(uuid4()), "minutes": minutes},
        )
        return res

    def count(self, table: Literal["intake_tasks", "intake_work"]) -> int:
        """Return the number of rows in ``table``."""
        queries = {
            "intake_tasks": "SELECT COUNT(*) FROM intake_tasks",
            "intake_work": "SELECT COUNT(*) FROM intake_work",
        }
        with closing(sqlite3.connect(self.db)) as db:
            return int(db.execute(queries[table]).fetchone()[0])

    def logged_total(self) -> int:
        """Return all minutes still logged, attached to a task or not."""
        with closing(sqlite3.connect(self.db)) as db:
            return int(db.execute("SELECT SUM(minutes) FROM intake_work").fetchone()[0])

    def attached_total(self) -> int:
        """Return the minutes logged against a task that still exists."""
        with closing(sqlite3.connect(self.db)) as db:
            return int(
                db.execute(
                    "SELECT COALESCE(SUM(w.minutes),0) FROM intake_work w"
                    " JOIN intake_tasks t ON t.owner=w.owner AND t.id=w.task"
                ).fetchone()[0]
            )

    def parallel(self, calls: list[Callable[[], Response]]) -> list[int]:
        """Run ``calls`` on separate threads and return their status codes."""
        with ThreadPoolExecutor(len(calls)) as pool:
            return [
                future.result().status_code
                for future in [pool.submit(c) for c in calls]
            ]


class TaskCapTests(StorageCase):
    """The cap counts unfinished, upcoming tasks only."""

    def test_thirty_upcoming_tasks_then_refused(self) -> None:
        """The 31st unfinished upcoming task is refused."""
        self.assertEqual(
            self.confirm(*(task() for _ in range(MAX_TASKS))).status_code, 200
        )
        self.assertEqual(self.confirm(task()).status_code, 422)

    def test_finished_tasks_do_not_count(self) -> None:
        """Tasks with no minutes left free their place."""
        done = [task() for _ in range(5)]
        self.confirm(*done, *(task() for _ in range(MAX_TASKS - 5)))
        for item in done:
            self.assertEqual(self.log(item, 60).status_code, 200)
        self.assertEqual(self.confirm(*(task() for _ in range(5))).status_code, 200)
        self.assertEqual(self.confirm(task()).status_code, 422)

    def test_past_due_tasks_do_not_count(self) -> None:
        """Tasks whose deadline has passed free their place."""
        self.confirm(*(task(due=PAST) for _ in range(5)))
        self.confirm(*(task() for _ in range(MAX_TASKS)))
        self.assertEqual(self.confirm(task()).status_code, 422)
        with patch.object(api, "utc_now", lambda: NOW + timedelta(days=30)):
            self.assertEqual(self.confirm(task()).status_code, 200)

    def test_reconfirming_a_task_does_not_grow_the_count(self) -> None:
        """Upserting an existing id is not a new task."""
        batch = [task() for _ in range(MAX_TASKS)]
        self.confirm(*batch)
        self.assertEqual(self.confirm(dict(batch[0], title="Renamed")).status_code, 200)

    def test_stored_ceiling_protects_the_database(self) -> None:
        """Finished tasks are not free forever: a total ceiling asks to clear."""
        with patch.object(api, "MAX_STORED_TASKS", 4):
            batch = [task() for _ in range(4)]
            self.confirm(*batch)
            for item in batch:
                self.log(item, 60)
            res = self.confirm(task())
        self.assertEqual(res.status_code, 422)
        self.assertIn("finished", res.json()["detail"])


class ClearFinishedTests(StorageCase):
    """POST /tasks/clear-finished removes finished tasks and their work."""

    def clear(
        self, client: TestClient | None = None, headers: dict[str, str] | None = None
    ) -> Response:
        """Call the endpoint, with the CSRF header unless ``headers`` replaces it."""
        res: Response = (client or self.client).post(
            BASE + "/tasks/clear-finished", headers=CSRF if headers is None else headers
        )
        return res

    def test_removes_only_finished_tasks_and_their_work(self) -> None:
        """Finished tasks and their entries go; unfinished ones keep theirs."""
        done, partly, untouched = task(), task(), task()
        self.confirm(done, partly, untouched)
        self.log(done, 60)
        self.log(partly, 20)
        res = self.clear()
        self.assertEqual((res.status_code, res.json()), (200, {"removed": 1}))
        ids = {t["id"] for t in self.client.get(BASE + "/workspace").json()["tasks"]}
        self.assertEqual(ids, {partly["id"], untouched["id"]})
        # The finished task's minutes stay as an unattached entry (tombstone).
        self.assertEqual(self.count("intake_work"), 2)
        self.assertEqual(self.logged_total(), 80)
        self.assertEqual(self.attached_total(), 20)

    def test_deleting_a_task_keeps_its_minutes_in_the_daily_total(self) -> None:
        """Logged minutes still count for their day after the task is deleted."""
        item = task()
        self.confirm(item)
        self.log(item, 60)
        self.assertEqual(
            self.client.delete(f"{BASE}/tasks/{item['id']}").status_code, 204
        )
        self.assertEqual(self.logged_total(), 60)
        # Re-saving the same task id starts from its full estimate again.
        self.confirm(item)
        saved = self.client.get(BASE + "/workspace").json()["tasks"][0]
        self.assertEqual(saved["completed_minutes"], 0)

    def test_is_owner_scoped(self) -> None:
        """Another workspace's finished tasks are untouched."""
        mine, theirs = task(), task()
        self.confirm(mine)
        self.log(mine, 60)
        stranger = TestClient(app)
        self.confirm(theirs, client=stranger)
        stranger.post(
            f"{BASE}/tasks/{theirs['id']}/work",
            json={"entry_id": str(uuid4()), "minutes": 60},
        )
        self.assertEqual(self.clear().json(), {"removed": 1})
        self.assertEqual(len(stranger.get(BASE + "/workspace").json()["tasks"]), 1)
        # Mine is detached, theirs untouched and still attached to their task.
        self.assertEqual(self.count("intake_work"), 2)
        self.assertEqual(self.attached_total(), 60)

    def test_requires_the_csrf_header(self) -> None:
        """A request without the app's own header is refused and changes nothing."""
        item = task()
        self.confirm(item)
        self.log(item, 60)
        for headers in ({}, {"X-Requested-With": "other"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.clear(headers=headers).status_code, 403)
        self.assertEqual(self.count("intake_tasks"), 1)

    def test_nothing_finished_removes_nothing(self) -> None:
        """An empty result is a success with a zero count."""
        self.confirm(task())
        self.assertEqual(self.clear().json(), {"removed": 0})
        self.assertEqual(self.count("intake_tasks"), 1)


class ConcurrencyTests(StorageCase):
    """``BEGIN IMMEDIATE`` makes the cap and idempotency hold under races."""

    def test_parallel_confirms_cannot_exceed_the_cap(self) -> None:
        """With one place left, exactly one of many simultaneous confirms wins."""
        self.confirm(*(task() for _ in range(MAX_TASKS - 1)))
        browsers = [self.browser() for _ in range(THREADS)]
        statuses = self.parallel(
            [partial(self.confirm, task(), client=other) for other in browsers]
        )
        self.assertEqual(sorted(statuses), [200] + [422] * (THREADS - 1))
        self.assertEqual(self.count("intake_tasks"), MAX_TASKS)

    def test_parallel_distinct_logs_cannot_exceed_the_estimate(self) -> None:
        """Simultaneous 40-minute entries on a 60-minute task: one fits."""
        item = task()
        self.confirm(item)
        calls = [(lambda: self.log(item, 40)) for _ in range(THREADS)]
        statuses = self.parallel(calls)
        self.assertEqual(sorted(statuses), [200] + [409] * (THREADS - 1))
        self.assertEqual(self.count("intake_work"), 1)

    def test_parallel_retries_of_one_entry_log_once(self) -> None:
        """The same entry id sent many times at once is stored once."""
        item = task()
        self.confirm(item)
        entry = str(uuid4())
        calls = [(lambda: self.log(item, 40, entry)) for _ in range(THREADS)]
        self.assertEqual(self.parallel(calls), [200] * THREADS)
        self.assertEqual(self.count("intake_work"), 1)

    def test_parallel_capped_logging_never_over_logs(self) -> None:
        """Simultaneous capped logs share the remaining minutes."""
        item = task()
        self.confirm(item)
        with ThreadPoolExecutor(THREADS) as pool:
            futures = [
                pool.submit(log_work_capped, self.owner, item["id"], str(uuid4()), 25)
                for _ in range(THREADS)
            ]
            logged = sorted(f.result() for f in futures)
        self.assertEqual(logged, [0] * (THREADS - 3) + [10, 25, 25])


class LogWorkCappedTests(StorageCase):
    """Direct behaviour of :func:`intake.api.log_work_capped`."""

    def setUp(self) -> None:
        """Confirm one 60-minute task."""
        super().setUp()
        self.item = task()
        self.confirm(self.item)

    def capped(
        self, minutes: int, entry: str | None = None, owner: str | None = None
    ) -> int:
        """Log ``minutes`` against the task as ``owner``."""
        return log_work_capped(
            owner or self.owner, self.item["id"], entry or str(uuid4()), minutes
        )

    def test_logs_what_was_asked_when_room_remains(self) -> None:
        """A request within the estimate is logged in full."""
        self.assertEqual(self.capped(45), 45)

    def test_caps_at_the_remaining_minutes(self) -> None:
        """A request beyond what is left logs only the remainder."""
        self.assertEqual(self.capped(45), 45)
        self.assertEqual(self.capped(45), 15)
        self.assertEqual(self.capped(45), 0)
        self.assertEqual(self.count("intake_work"), 2)

    def test_same_entry_is_idempotent(self) -> None:
        """A retried entry returns the first answer and logs nothing more."""
        entry = str(uuid4())
        self.assertEqual(self.capped(45, entry), 45)
        self.assertEqual(self.capped(10, entry), 45)
        self.assertEqual(self.count("intake_work"), 1)

    def test_unknown_or_foreign_task_logs_nothing(self) -> None:
        """A deleted task or another workspace's task yields 0."""
        self.assertEqual(self.capped(30, owner="someone else"), 0)
        self.assertEqual(log_work_capped(self.owner, str(uuid4()), str(uuid4()), 30), 0)
        self.assertEqual(self.count("intake_work"), 0)

    def test_negative_minutes_log_nothing(self) -> None:
        """A negative request is clamped to zero, never subtracting work."""
        self.assertEqual(self.capped(-5), 0)
        self.assertEqual(self.count("intake_work"), 0)

    def test_recorded_instant_is_stored_in_utc(self) -> None:
        """An aware ``recorded`` stamp is stored as UTC; a naive one is refused."""
        local = datetime(2026, 12, 2, 15, tzinfo=timezone(timedelta(hours=-5)))
        log_work_capped(self.owner, self.item["id"], str(uuid4()), 10, recorded=local)
        with closing(sqlite3.connect(self.db)) as db:
            stored = db.execute("SELECT recorded FROM intake_work").fetchone()[0]
        self.assertEqual(stored, "2026-12-02T20:00:00+00:00")
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            log_work_capped(
                self.owner,
                self.item["id"],
                str(uuid4()),
                10,
                recorded=datetime.fromisoformat("2026-12-02T00:00:00"),
            )


if __name__ == "__main__":
    unittest.main()


class RevisionTests(StorageCase):
    """Optimistic concurrency: a write based on an older read is refused."""

    def saved(self) -> dict[str, Any]:
        """Return the one saved task as the workspace endpoint shows it."""
        (saved,) = self.client.get(BASE + "/workspace").json()["tasks"]
        result: dict[str, Any] = saved
        return result

    def test_every_write_to_the_fields_bumps_the_revision(self) -> None:
        """Confirm and priority edits count; logged work does not."""
        item = task()
        self.confirm(item)
        self.assertEqual(self.saved()["revision"], 1)
        self.confirm(item | {"minutes": 70})
        self.assertEqual(self.saved()["revision"], 2)
        self.client.patch(f"{BASE}/tasks/{item['id']}", json={"priority": "high"})
        self.assertEqual(self.saved()["revision"], 3)
        self.log(item, 10)
        self.assertEqual(self.saved()["revision"], 3)

    def test_a_recreated_task_never_reuses_a_revision(self) -> None:
        """Delete then save under the same id cannot match a stale tab's revision."""
        item = task()
        self.confirm(item)
        stale = self.saved()["revision"]
        self.client.delete(f"{BASE}/tasks/{item['id']}")
        self.confirm(item)
        self.assertNotEqual(self.saved()["revision"], stale)
        res = self.confirm(item | {"minutes": 99, "revision": stale})
        self.assertEqual(res.status_code, 409)
        self.assertEqual(self.saved()["estimated_minutes"], 60)

    def test_confirm_with_an_old_revision_is_refused(self) -> None:
        """A save based on a stale read changes nothing and answers 409."""
        item = task()
        self.confirm(item)
        self.confirm(item | {"minutes": 70})  # Another tab edits first.
        res = self.confirm(item | {"minutes": 80, "revision": 1})
        self.assertEqual(res.status_code, 409)
        self.assertIn("changed since you looked", res.json()["detail"])
        self.assertEqual(self.saved()["estimated_minutes"], 70)
        self.assertEqual(
            self.confirm(item | {"minutes": 80, "revision": 2}).status_code, 200
        )
        self.assertEqual(self.saved()["estimated_minutes"], 80)

    def test_priority_edit_with_an_old_revision_is_refused(self) -> None:
        """The priority route honors the revision when one is sent."""
        item = task()
        self.confirm(item)
        self.confirm(item | {"minutes": 70})
        url = f"{BASE}/tasks/{item['id']}"
        stale = self.client.patch(url, json={"priority": "high", "revision": 1})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.saved()["priority"], "normal")
        fresh = self.client.patch(url, json={"priority": "high", "revision": 2})
        self.assertEqual(fresh.status_code, 200)

    def test_kind_edit_is_revision_checked(self) -> None:
        """Marking a task as an exam bumps its revision and honors a stale one."""
        item = task()
        self.confirm(item)
        self.assertEqual(self.saved()["kind"], "assignment")
        self.confirm(item | {"minutes": 70})
        url = f"{BASE}/tasks/{item['id']}"
        stale = self.client.patch(url, json={"kind": "exam", "revision": 1})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.saved()["kind"], "assignment")
        fresh = self.client.patch(url, json={"kind": "exam", "revision": 2})
        self.assertEqual(fresh.status_code, 200)
        self.assertEqual(
            fresh.json(),
            {"priority": "normal", "kind": "exam", "prerequisites": []},
        )
        self.assertEqual(self.saved()["kind"], "exam")
        self.assertEqual(self.saved()["revision"], 3)
        bad = self.client.patch(url, json={"kind": "lecture"})
        self.assertEqual(bad.status_code, 422)

    def test_saving_without_a_kind_keeps_an_exam(self) -> None:
        """Older clients (and pace apply) re-save tasks without a kind."""
        item = task()
        self.confirm(item | {"kind": "exam"})
        self.assertEqual(self.saved()["kind"], "exam")
        self.confirm(item | {"minutes": 70, "revision": self.saved()["revision"]})
        self.assertEqual(self.saved()["kind"], "exam")
        self.confirm(item | {"kind": "assignment"})
        self.assertEqual(self.saved()["kind"], "assignment")

    def test_parallel_edits_from_one_revision_let_only_one_win(self) -> None:
        """Simultaneous saves of the same revision cannot both apply."""
        item = task()
        self.confirm(item)
        browsers = [self.browser() for _ in range(THREADS)]
        statuses = self.parallel(
            [
                partial(
                    self.confirm, item | {"minutes": 61 + n, "revision": 1}, client=b
                )
                for n, b in enumerate(browsers)
            ]
        )
        self.assertEqual(sorted(statuses), [200] + [409] * (THREADS - 1))
        self.assertEqual(self.saved()["revision"], 2)

    def test_migration_gives_existing_tasks_revision_one(self) -> None:
        """A database from before revisions upgrades in place."""
        old = self.db.with_name("old.db")
        with closing(sqlite3.connect(old)) as db, db:
            for step in api.MIGRATIONS[:2]:
                for statement in step:
                    db.execute(statement)
            db.execute("PRAGMA user_version = 2")
            db.execute(
                "INSERT INTO intake_tasks(owner,id,title,course,due,timezone,minutes,"
                "priority,source,page,excerpt) VALUES ('o','t','T','C',"
                "'2026-12-10T00:00:00+00:00','UTC',30,'normal','s.pdf',1,'old')"
            )
        with closing(sqlite3.connect(old)) as db:
            api.migrate(db)
            revision = db.execute("SELECT revision FROM intake_tasks").fetchone()[0]
        self.assertEqual(revision, 1)
