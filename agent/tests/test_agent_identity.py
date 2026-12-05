"""Tests for mapping an authenticated identity to one workspace owner."""

import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import httpx2
from fastapi.testclient import TestClient

from agent.api import CSRF_HEADER, CSRF_VALUE, app
from agent.identity import owner_for
from evaluation.intake.make_pdfs import render
from intake.api import COOKIE_NAME, TOKEN, model_transport
from intake.api import app as intake_app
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


class IdentityHarness(unittest.TestCase):
    """Isolated storage and a configured identity header for the full app."""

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


class IdentityApiTests(IdentityHarness):
    """Every mounted app resolves the same owner from the trusted header."""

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


class IdentityHardeningTests(IdentityApiTests):
    """Review follow-ups: duplicate headers, standalone apps, more routes."""

    def test_duplicate_or_merged_identity_headers_are_rejected(self) -> None:
        """A client copy plus a proxy copy must not resolve to either identity."""
        client = self.client(None)
        for raw in (
            [(HEADER.encode(), b"victim"), (HEADER.encode(), b"attacker")],
            [(HEADER.encode(), b"victim, attacker")],
        ):
            with self.subTest(raw=raw):
                response = client.get("/api/agent/history", headers=raw)
                self.assertEqual(response.status_code, 401)
                self.assertIn("WWW-Authenticate", response.headers)

    def test_identity_applies_to_intake_routes_and_export(self) -> None:
        """Routes served by the intake app and the export use the identity."""
        laptop, phone = self.client("alice"), self.client("alice")
        self.assertEqual(
            self.client(None).get("/api/intake/search?q=lab").status_code, 401
        )
        laptop.post(
            "/api/intake/confirm",
            json={"timezone": "America/New_York", "tasks": [TASK]},
        ).raise_for_status()
        self.assertEqual(phone.get("/api/intake/search?q=lab").json(), [TASK["id"]])
        version = laptop.post(
            "/api/scheduling/preview",
            json={"start_date": "2026-11-25", "timezone": "America/New_York"},
        ).json()["version_id"]
        laptop.post(f"/api/scheduling/versions/{version}/approve").raise_for_status()
        restored = phone.get("/api/scheduling/versions/latest-approved").json()
        self.assertEqual(restored["plan"]["version_id"], version)
        download = phone.get(f"/api/scheduling/versions/{version}/calendar.ics")
        self.assertEqual(download.status_code, 200)
        self.assertEqual(
            self.client("bob")
            .get(f"/api/scheduling/versions/{version}/calendar.ics")
            .status_code,
            404,
        )

    def test_secret_whitespace_is_ignored(self) -> None:
        """A trailing newline from an env file does not change owners."""
        with patch.dict(os.environ, {"DEADLINE_IDENTITY_SECRET": SECRET + "\n"}):
            self.assertEqual(
                self.client("alice").get("/api/intake/workspace").status_code, 200
            )
        self.assertEqual(owner_for("alice", SECRET + "\n "), owner_for("alice", SECRET))

    def test_standalone_apps_refuse_to_run_without_identity(self) -> None:
        """Intake or scheduling served alone fails closed when sign-in is on."""
        for standalone in (intake_app, scheduling_app):
            with (
                self.subTest(app=standalone.title),
                patch.dict(standalone.dependency_overrides, clear=True),
            ):
                client = TestClient(standalone, headers={HEADER: "alice"})
                self.addCleanup(client.close)
                path = (
                    "/api/intake/workspace"
                    if standalone is intake_app
                    else "/api/scheduling/constraints"
                )
                self.assertEqual(client.get(path).status_code, 503)

    def test_unconfigured_header_is_ignored(self) -> None:
        """Without the setting, the header does not merge cookie workspaces."""
        with patch.dict(os.environ, {"DEADLINE_IDENTITY_HEADER": ""}):
            first, second = self.client("alice"), self.client("alice")
            first.post(
                "/api/intake/confirm",
                json={"timezone": "America/New_York", "tasks": [TASK]},
            ).raise_for_status()
            self.assertEqual(second.get("/api/intake/workspace").json()["tasks"], [])


class CrossSiteRequestTests(IdentityHarness):
    """Agent writes refuse cross-site requests, which a proxy login would allow."""

    def test_identity_mode_requires_the_header_or_a_same_origin_fetch(self) -> None:
        """Without proof of same-origin, an agent write is refused with 403."""
        alice = self.client("alice")
        path = "/api/agent/proposals/missing/dismiss"
        self.assertEqual(alice.post(path).status_code, 403)
        self.assertEqual(alice.delete("/api/agent/history").status_code, 403)
        self.assertIn("same site", alice.post(path).json()["detail"])
        for headers in (
            {CSRF_HEADER: CSRF_VALUE},
            {"Sec-Fetch-Site": "same-origin"},
        ):
            with self.subTest(headers=headers):
                # The guard passes; the route itself reports the missing proposal.
                self.assertEqual(alice.post(path, headers=headers).status_code, 404)
        self.assertEqual(
            alice.post(path, headers={CSRF_HEADER: "something-else"}).status_code, 403
        )
        self.assertEqual(alice.get("/api/agent/history").status_code, 200)

    def test_cross_site_fetches_are_refused_in_every_mode(self) -> None:
        """A browser-labelled cross-site write is refused even with cookies."""
        with patch.dict(os.environ, {"DEADLINE_IDENTITY_HEADER": ""}):
            client = self.client(None)
            path = "/api/agent/proposals/missing/dismiss"
            for site in ("cross-site", "same-site"):
                with self.subTest(site=site):
                    response = client.post(path, headers={"Sec-Fetch-Site": site})
                    self.assertEqual(response.status_code, 403)
            self.assertEqual(client.post(path).status_code, 404)
            self.assertEqual(
                client.post(path, headers={"Sec-Fetch-Site": "none"}).status_code, 404
            )
            self.assertEqual(
                client.get(
                    "/api/agent/history", headers={"Sec-Fetch-Site": "cross-site"}
                ).status_code,
                200,
            )


MODEL_HEADERS = {
    "X-Model-Provider": "openrouter",
    "X-Model-Name": "vendor/model:free",
    "X-Model-Key": "SENTINEL-identity-parse-test-value",
    CSRF_HEADER: CSRF_VALUE,
}


class ParseIdentityTests(IdentityHarness):
    """The parse routes need the workspace identity before any model call."""

    def setUp(self) -> None:
        """Record every provider request the intake app would make."""
        super().setUp()
        self.requests: list[httpx2.Request] = []

        def handle(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            body = {"choices": [{"message": {"content": '{"items": []}'}}]}
            return httpx2.Response(200, json=body)

        transport = patch.dict(
            intake_app.dependency_overrides,
            {model_transport: lambda: httpx2.MockTransport(handle)},
        )
        transport.start()
        self.addCleanup(transport.stop)

    def parse(self, client: TestClient) -> int:
        """Post pasted text and a PDF with the model headers; return both codes."""
        text = client.post(
            "/api/intake/parse/text",
            json={"text": "Lab 1 due Nov 29, 2026 at 5 PM"},
            headers={"X-Requested-With": "deadline-rescue"} | dict(MODEL_HEADERS),
        ).status_code
        pdf = client.post(
            "/api/intake/parse/pdf",
            files={"file": ("lab.pdf", render("Lab 1 due Nov 29, 2026 at 5 PM"))},
            headers={"X-Requested-With": "deadline-rescue"} | dict(MODEL_HEADERS),
        ).status_code
        self.assertEqual(text, pdf)
        return text

    def test_sign_in_mode_without_an_identity_refuses_before_any_call(self) -> None:
        """No identity is a 401 and a weak secret a 503; neither calls the model."""
        self.assertEqual(self.parse(self.client(None)), 401)
        with patch.dict(os.environ, {"DEADLINE_IDENTITY_SECRET": "short"}):
            self.assertEqual(self.parse(self.client("alice")), 503)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.parse(self.client("alice")), 200)
        self.assertEqual(len(self.requests), 2)

    def test_the_standalone_intake_app_refuses_in_sign_in_mode(self) -> None:
        """Intake's own app refuses an anonymous parse and calls nothing.

        It answers 503 when served alone, or 401 once ``agent.api`` (imported
        here) has installed its identity override on the same app object.
        """
        client = TestClient(intake_app)
        self.addCleanup(client.close)
        self.assertIn(self.parse(client), (401, 503))
        self.assertEqual(self.requests, [])

    def test_cookie_mode_still_parses(self) -> None:
        """Without the header setting a cookie workspace parses as before."""
        with patch.dict(os.environ, {"DEADLINE_IDENTITY_HEADER": ""}):
            self.assertEqual(self.parse(self.client(None)), 200)
