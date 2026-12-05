"""HTTP contract tests: deletion, calendar replacement, cookies, limits, schema.

The DELETE routes and the ``replaced`` flag are a fixed contract with the UI:

* ``DELETE /api/intake/tasks/{task_id}`` -> 204, or 404 outside the workspace.
* ``DELETE /api/intake/calendars/{source}`` -> 204, or 404 for an unknown file.
* ``DELETE /api/intake/workspace`` -> 204 and an expired workspace cookie.
* ``POST /api/intake/calendar`` -> ``{"count", "source", "replaced"}``.
"""

import asyncio
import os
import sqlite3
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import quote
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx2 import Response
from starlette.types import Message

from intake import api
from intake.api import COOKIE_NAME, app, planning_inputs
from intake.tests.inline_sandbox import use_inline_sandbox
from intake.tests.legacy_plans import write_legacy_plan

BASE = "/api/intake"
NY = "America/New_York"
CALENDAR = b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:a
DTSTART:20261124T150000Z
DTEND:20261124T160000Z
END:VEVENT
END:VCALENDAR
"""


def task(**overrides: object) -> dict[str, Any]:
    """Return a valid confirmation payload entry, with optional overrides."""
    base: dict[str, Any] = {
        "id": str(uuid4()),
        "title": "Problem Set",
        "course": "COMS W4111",
        "due": "2026-11-29T17:00",
        "minutes": 60,
        "priority": "normal",
        "source": "Manual entry",
        "page": 1,
        "excerpt": "",
    }
    base.update(overrides)
    return base


class ApiTestCase(unittest.TestCase):
    """Base class pointing the API at a throwaway SQLite database."""

    def setUp(self) -> None:
        """Create a temporary database and two independent browser clients."""
        use_inline_sandbox(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "data.db"
        env = patch.dict(os.environ, DEADLINE_DB=str(self.db))
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.other = TestClient(app)

    def confirm(self, client: TestClient, *tasks: dict[str, Any]) -> Response:
        """Confirm ``tasks`` in ``client``'s workspace."""
        res: Response = client.post(
            BASE + "/confirm", json={"timezone": NY, "tasks": list(tasks)}
        )
        return res

    def upload(
        self, client: TestClient, name: str = "classes.ics", data: bytes = CALENDAR
    ) -> Response:
        """Import ``data`` as ``name`` for the Nov 22 window."""
        res: Response = client.post(
            BASE + "/calendar",
            data={"start": "2026-11-22", "timezone": NY},
            files={"file": (name, data)},
        )
        return res

    def state(self, client: TestClient) -> dict[str, list[dict[str, Any]]]:
        """Return ``client``'s workspace."""
        body: dict[str, list[dict[str, Any]]] = client.get(BASE + "/workspace").json()
        return body


class DeleteTaskTests(ApiTestCase):
    """DELETE /tasks/{task_id}."""

    def test_deletes_task_but_keeps_its_logged_minutes(self) -> None:
        """The task disappears and other tasks stay; its minutes remain logged."""
        keep, drop = task(title="Keep"), task(title="Drop")
        self.assertEqual(self.confirm(self.client, keep, drop).status_code, 200)
        work = {"entry_id": str(uuid4()), "minutes": 30}
        url = f"{BASE}/tasks/{drop['id']}"
        self.assertEqual(self.client.post(url + "/work", json=work).status_code, 200)
        res = self.client.delete(url)
        self.assertEqual((res.status_code, res.content), (204, b""))
        self.assertEqual(
            [t["title"] for t in self.state(self.client)["tasks"]], ["Keep"]
        )
        with closing(sqlite3.connect(self.db)) as db, db:
            # The minutes stay (detached) so they still count against the day.
            self.assertEqual(
                db.execute("SELECT SUM(minutes) FROM intake_work").fetchone()[0], 30
            )
        self.assertEqual(self.client.delete(url).status_code, 404)

    def test_other_workspace_gets_404_and_is_unaffected(self) -> None:
        """A task id from another workspace is not found and not deleted."""
        mine = task()
        self.confirm(self.client, mine)
        self.assertEqual(
            self.other.delete(f"{BASE}/tasks/{mine['id']}").status_code, 404
        )
        self.assertEqual(len(self.state(self.client)["tasks"]), 1)

    def test_invalid_id_is_422(self) -> None:
        """Task ids are UUIDs."""
        self.assertEqual(self.client.delete(f"{BASE}/tasks/nope").status_code, 422)


class DeleteCalendarTests(ApiTestCase):
    """DELETE /calendars/{source} and the import ``replaced`` flag."""

    def test_import_reports_replacement(self) -> None:
        """Re-importing the same file name replaces it and says so."""
        first = self.upload(self.client).json()
        self.assertEqual(
            first, {"count": 1, "source": "classes.ics", "replaced": False}
        )
        again = self.upload(self.client).json()
        self.assertEqual(again["replaced"], True)
        other = self.upload(self.other).json()
        self.assertEqual(other["replaced"], False)

    def test_deletes_window_and_busy_intervals(self) -> None:
        """Only the named file's coverage and intervals are removed."""
        name = "Work shifts #2.ics"
        self.upload(self.client, name)
        self.upload(self.client, "classes.ics")
        res = self.client.delete(f"{BASE}/calendars/{quote(name)}")
        self.assertEqual((res.status_code, res.content), (204, b""))
        state = self.state(self.client)
        self.assertEqual([c["source"] for c in state["calendars"]], ["classes.ics"])
        self.assertEqual({b["source"] for b in state["busy"]}, {"classes.ics"})
        self.assertEqual(
            self.client.delete(f"{BASE}/calendars/{quote(name)}").status_code, 404
        )

    def test_other_workspace_gets_404_and_is_unaffected(self) -> None:
        """Another workspace cannot delete this workspace's calendar."""
        self.upload(self.client)
        self.assertEqual(
            self.other.delete(f"{BASE}/calendars/classes.ics").status_code, 404
        )
        self.assertEqual(len(self.state(self.client)["busy"]), 1)

    def test_calendar_limit(self) -> None:
        """A workspace keeps at most MAX_CALENDARS files; replacing still works."""
        with patch.object(api, "MAX_CALENDARS", 2):
            self.assertEqual(self.upload(self.client, "a.ics").status_code, 200)
            self.assertEqual(self.upload(self.client, "b.ics").status_code, 200)
            res = self.upload(self.client, "c.ics")
            self.assertEqual(res.status_code, 422)
            self.assertIn("up to 2 calendar", res.json()["detail"])
            self.assertEqual(self.upload(self.client, "a.ics").status_code, 200)
            self.client.delete(f"{BASE}/calendars/b.ics")
            self.assertEqual(self.upload(self.client, "c.ics").status_code, 200)


class DeleteWorkspaceTests(ApiTestCase):
    """DELETE /workspace."""

    def test_clears_everything_and_expires_cookie(self) -> None:
        """Every intake row for the owner goes; other workspaces stay."""
        mine = task()
        self.confirm(self.client, mine)
        self.client.post(
            f"{BASE}/tasks/{mine['id']}/work",
            json={"entry_id": str(uuid4()), "minutes": 10},
        )
        self.upload(self.client)
        owner = self.client.cookies[COOKIE_NAME]
        write_legacy_plan(owner, uuid4(), [])
        self.confirm(self.other, task())
        res = self.client.delete(BASE + "/workspace")
        self.assertEqual((res.status_code, res.content), (204, b""))
        cookies = res.headers.get_list("set-cookie")
        self.assertEqual(len(cookies), 1)
        self.assertIn(f'{COOKIE_NAME}=""', cookies[0])
        self.assertIn("Max-Age=0", cookies[0])
        self.assertEqual(
            planning_inputs(owner),
            {"tasks": [], "busy": [], "calendars": [], "plans": []},
        )
        with closing(sqlite3.connect(self.db)) as db, db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM intake_work").fetchone()[0], 0
            )
        self.assertEqual(len(self.state(self.other)["tasks"]), 1)
        self.assertNotIn(COOKIE_NAME, self.client.cookies)
        self.assertEqual(self.state(self.client)["tasks"], [])
        self.assertNotEqual(self.client.cookies[COOKIE_NAME], owner)


class CookieTests(ApiTestCase):
    """The browser workspace cookie is issued and refreshed safely."""

    def cookie(self, res: Response) -> str:
        """Return the single workspace Set-Cookie header of ``res``."""
        headers = [
            h for h in res.headers.get_list("set-cookie") if h.startswith(COOKIE_NAME)
        ]
        self.assertEqual(len(headers), 1)
        return headers[0]

    def test_attributes_and_sliding_refresh(self) -> None:
        """Every request re-issues the same token with the full lifetime."""
        first = self.cookie(self.client.get(BASE + "/workspace"))
        token = self.client.cookies[COOKIE_NAME]
        for attribute in ("HttpOnly", "SameSite=strict", "Path=/", "Max-Age=15552000"):
            self.assertIn(attribute, first)
        self.assertNotIn("Secure", first)
        again = self.cookie(self.client.get(BASE + "/workspace"))
        self.assertIn(f"{COOKIE_NAME}={token}", again)
        self.assertIn("Max-Age=15552000", again)

    def test_secure_flag(self) -> None:
        """COOKIE_SECURE=1 marks the cookie Secure."""
        with patch.dict(os.environ, COOKIE_SECURE="1"):
            header = self.cookie(self.client.get(BASE + "/workspace"))
        self.assertIn("Secure", header)

    def test_invalid_token_is_replaced(self) -> None:
        """A malformed cookie is never used as an owner id."""
        client = TestClient(app, cookies={COOKIE_NAME: "short"})
        header = self.cookie(client.get(BASE + "/workspace"))
        self.assertNotIn(f"{COOKIE_NAME}=short", header)


class LimitTests(ApiTestCase):
    """Request-size and deadline validation."""

    def test_oversized_content_length_is_rejected_before_parsing(self) -> None:
        """Bodies declared larger than the biggest upload cap get 413."""
        size = api.MAX_BODY_BYTES + 1
        res = self.client.post(
            BASE + "/parse/pdf",
            content=b"x",
            headers={
                "X-Requested-With": "deadline-rescue",
                "content-length": str(size),
                "content-type": "application/pdf",
            },
        )
        self.assertEqual(res.status_code, 413)
        self.assertIn("too large", res.json()["detail"])

    def test_chunked_body_over_the_cap_is_rejected_while_streaming(self) -> None:
        """A body sent without ``Content-Length`` is counted as it arrives."""

        def chunks() -> Iterator[bytes]:
            boundary = b"--b\r\n"
            yield boundary
            yield b'Content-Disposition: form-data; name="file"; filename="a.pdf"\r\n'
            yield b"Content-Type: application/pdf\r\n\r\n"
            for _ in range(api.MAX_BODY_BYTES // 65_536 + 2):
                yield b"x" * 65_536

        res = self.client.post(
            BASE + "/parse/pdf",
            content=chunks(),
            headers={
                "X-Requested-With": "deadline-rescue",
                "content-type": "multipart/form-data; boundary=b",
            },
        )
        self.assertEqual(res.status_code, 413)
        self.assertIn("too large", res.json()["detail"])

    def test_chunked_body_stops_being_read_past_the_cap(self) -> None:
        """The app stops pulling chunks soon after the cap, not at the end."""
        chunk = 65_536
        total = 4 * api.MAX_BODY_BYTES // chunk
        served = 0
        sent: list[Message] = []

        async def receive() -> Message:
            nonlocal served
            served += 1
            if served == 1:
                head = (
                    b"--b\r\n"
                    b'Content-Disposition: form-data; name="file"; filename="a.pdf"'
                    b"\r\nContent-Type: application/pdf\r\n\r\n"
                )
                return {"type": "http.request", "body": head, "more_body": True}
            return {
                "type": "http.request",
                "body": b"x" * chunk,
                "more_body": served < total,
            }

        async def send(message: Message) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": BASE + "/parse/pdf",
            "raw_path": (BASE + "/parse/pdf").encode(),
            "root_path": "",
            "query_string": b"",
            "headers": [(b"content-type", b"multipart/form-data; boundary=b")],
            "client": ("127.0.0.1", 1),
            "server": ("testserver", 80),
        }
        asyncio.run(app(scope, receive, send))
        self.assertEqual(sent[0]["status"], 413)
        self.assertLessEqual(served, api.MAX_BODY_BYTES // chunk + 2)

    def test_date_only_deadline_is_rejected(self) -> None:
        """``2026-11-29`` would silently become midnight, so it is refused."""
        for due in ("2026-11-29", " 2026-11-29 "):
            with self.subTest(due=due):
                res = self.confirm(self.client, task(due=due))
                self.assertEqual(res.status_code, 422)
                self.assertIn("time", str(res.json()["detail"]))
        self.assertEqual(
            self.confirm(self.client, task(due="2026-11-29 17:00")).status_code, 200
        )


class SchemaTests(ApiTestCase):
    """Versioned schema migrations."""

    def test_legacy_database_is_upgraded_in_place(self) -> None:
        """A pre-versioning database (version 0) keeps its rows and gains tables."""
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute(
                "CREATE TABLE intake_tasks (owner TEXT, id TEXT, title TEXT,"
                " course TEXT, due TEXT, timezone TEXT, minutes INTEGER,"
                " priority TEXT, source TEXT, page INTEGER, excerpt TEXT,"
                " PRIMARY KEY(owner,id))"
            )
            db.execute(
                "INSERT INTO intake_tasks VALUES ('o','t','Old','C',"
                "'2026-11-29T22:00:00+00:00','UTC',30,'normal','s',1,'')"
            )
        self.assertEqual(planning_inputs("o")["tasks"][0]["title"], "Old")
        with closing(sqlite3.connect(self.db)) as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(version, api.SCHEMA_VERSION)

    def test_newer_database_is_refused(self) -> None:
        """A database written by a newer release is not silently downgraded."""
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute(f"PRAGMA user_version = {api.SCHEMA_VERSION + 1}")
        with self.assertRaisesRegex(RuntimeError, "newer"):
            planning_inputs("o")


if __name__ == "__main__":
    unittest.main()
