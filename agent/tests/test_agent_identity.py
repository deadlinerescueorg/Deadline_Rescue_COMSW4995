"""Tests for mapping an authenticated identity to one workspace owner."""

import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from agent.api import app
from agent.identity import owner_for
from intake.api import COOKIE_NAME, TOKEN
from scheduling.api import app as scheduling_app
from scheduling.api import planning_time

HEADER = "X-Forwarded-User"
SECRET = "s" * 32
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
TASK = {
    "id": "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01",
    "title": "Lab report",
    "course": "CHEM 101",
    "due": "2026-11-25T13:00:00",
    "minutes": 60,
    "priority": "normal",
    "source": "lab.pdf",
    "page": 1,
    "excerpt": "Submit it.",
}


class OwnerForTests(unittest.TestCase):
    """The derived owner is stable, keyed and shaped like a workspace token."""

    def test_stable_keyed_and_token_shaped(self) -> None:
        """Same identity and secret give the same owner; others differ."""
        owner = owner_for("alice@example.edu", SECRET)
        self.assertTrue(TOKEN.fullmatch(owner))
        self.assertEqual(owner, owner_for("alice@example.edu", SECRET))
        self.assertNotEqual(owner, owner_for("bob@example.edu", SECRET))
        self.assertNotEqual(owner, owner_for("alice@example.edu", "t" * 32))
        self.assertNotIn("alice", owner)


class IdentityApiTests(unittest.TestCase):
    """Every mounted app resolves the same owner from the trusted header."""

    def setUp(self) -> None:
        """Isolate storage, freeze the clock and configure the header."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.environ = {
            "DEADLINE_DB": str(Path(folder.name) / "intake.sqlite3"),
            "DEADLINE_PLAN_DB": str(Path(folder.name) / "plans.sqlite3"),
            "DEADLINE_AGENT_DB": str(Path(folder.name) / "agent.sqlite3"),
            "DEADLINE_IDENTITY_HEADER": HEADER,
            "DEADLINE_IDENTITY_SECRET": SECRET,
        }
        environment = patch.dict(os.environ, self.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for target in (app, scheduling_app):
            clock = patch.dict(
                target.dependency_overrides, {planning_time: lambda: NOW}
            )
            clock.start()
            self.addCleanup(clock.stop)

    def client(self, identity: str | None) -> TestClient:
        """Open a session that sends the identity header, if any."""
        headers = {} if identity is None else {HEADER: identity}
        client = TestClient(app, headers=headers)
        self.addCleanup(client.close)
        return client

    def test_identity_follows_the_user_across_devices(self) -> None:
        """Two sessions for one identity share intake, plans and agent memory."""
        laptop, phone = self.client("alice"), self.client("alice")
        laptop.post(
            "/api/intake/confirm",
            json={"timezone": "America/New_York", "tasks": [TASK]},
        ).raise_for_status()
        self.assertNotIn(COOKIE_NAME, laptop.cookies)
        tasks = phone.get("/api/intake/workspace").json()["tasks"]
        self.assertEqual([t["id"] for t in tasks], [TASK["id"]])
        preview = phone.post(
            "/api/scheduling/preview",
            json={"start_date": "2026-11-25", "timezone": "America/New_York"},
        )
        version = preview.json()["version_id"]
        approve = laptop.post(f"/api/scheduling/versions/{version}/approve")
        self.assertEqual(approve.status_code, 200)
        self.assertEqual(phone.get("/api/agent/history").status_code, 200)

    def test_other_identities_and_cookies_are_isolated(self) -> None:
        """A different identity, or a forged cookie, cannot reach the data."""
        alice = self.client("alice")
        alice.post(
            "/api/intake/confirm",
            json={"timezone": "America/New_York", "tasks": [TASK]},
        ).raise_for_status()
        bob = self.client("bob")
        self.assertEqual(bob.get("/api/intake/workspace").json()["tasks"], [])
        bob.cookies.set(COOKIE_NAME, owner_for("alice", SECRET))
        self.assertEqual(bob.get("/api/intake/workspace").json()["tasks"], [])

    def test_missing_or_invalid_identity_is_rejected(self) -> None:
        """Without a usable header every route answers 401."""
        for identity in (None, "", "  ", "x" * 300):
            with self.subTest(identity=identity):
                client = self.client(identity)
                for path in (
                    "/api/intake/workspace",
                    "/api/scheduling/constraints",
                    "/api/agent/history",
                ):
                    self.assertEqual(client.get(path).status_code, 401, path)

    def test_header_without_a_strong_secret_is_a_server_error(self) -> None:
        """Misconfiguration fails closed instead of trusting raw identities."""
        for secret in ("", "short"):
            with (
                self.subTest(secret=secret),
                patch.dict(os.environ, {"DEADLINE_IDENTITY_SECRET": secret}),
            ):
                response = self.client("alice").get("/api/intake/workspace")
                self.assertEqual(response.status_code, 503)

    def test_cookie_workspaces_remain_when_unconfigured(self) -> None:
        """Without the header setting, browser cookies still define workspaces."""
        with patch.dict(os.environ, {"DEADLINE_IDENTITY_HEADER": ""}):
            client = self.client("alice")
            self.assertEqual(client.get("/api/intake/workspace").status_code, 200)
            self.assertTrue(TOKEN.fullmatch(client.cookies[COOKIE_NAME]))
