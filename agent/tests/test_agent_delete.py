"""Deleting a workspace removes its data from every store, and only its data.

The full app layers three SQLite stores: intake (assignments, work, calendars),
scheduling (plan versions, approvals, study limits) and agent memory (chat,
action log, decisions, proposals). ``DELETE /api/intake/workspace`` must clear
all three for the requesting owner. It keeps the chat-turn rate-limit rows, so
a signed-in user (whose owner is stable) cannot reset a chat quota by deleting.
"""

import os
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from agent.api import app
from agent.identity import owner_for
from agent.tests.test_agent_api import (
    EXAMPLES,
    NOW,
    OTHER_ID,
    TASK_ID,
    WINDOW,
    AgentHarness,
    assignment,
    call,
    say,
)
from intake.api import COOKIE_NAME
from scheduling.api import app as scheduling_app
from scheduling.api import planning_time
from scheduling.plan_store import PlanStore

CSRF = {"X-Requested-With": "deadline-rescue"}
WORKSPACE = "/api/intake/workspace"

# One fixed query per owner-keyed table, grouped by the store that holds it.
# Literal SQL keeps table names out of string formatting.
INTAKE_COUNTS = {
    "intake_tasks": "SELECT COUNT(*) FROM intake_tasks WHERE owner=?",
    "intake_work": "SELECT COUNT(*) FROM intake_work WHERE owner=?",
    "intake_busy": "SELECT COUNT(*) FROM intake_busy WHERE owner=?",
    "intake_calendars": "SELECT COUNT(*) FROM intake_calendars WHERE owner=?",
}
PLAN_COUNTS = {
    "plan_versions": "SELECT COUNT(*) FROM plan_versions WHERE owner=?",
    "workspace_constraints": (
        "SELECT COUNT(*) FROM workspace_constraints WHERE owner=?"
    ),
}
AGENT_COUNTS = {
    "agent_messages": "SELECT COUNT(*) FROM agent_messages WHERE owner=?",
    "agent_actions": "SELECT COUNT(*) FROM agent_actions WHERE owner=?",
    "agent_decisions": "SELECT COUNT(*) FROM agent_decisions WHERE owner=?",
    "agent_proposals": "SELECT COUNT(*) FROM agent_proposals WHERE owner=?",
}
TURNS = "SELECT COUNT(*) FROM agent_turns WHERE owner=?"


def count(path: str, query: str, owner: str) -> int:
    """Run one fixed ``COUNT(*)`` query for ``owner`` against ``path``."""
    with sqlite3.connect(path) as database:
        (total,) = database.execute(query, (owner,)).fetchone()
    return int(total)


def stored(owner: str, *, agent: bool = True) -> dict[str, int]:
    """Return row counts for ``owner`` in every configured store."""
    stores = [
        (os.environ["DEADLINE_DB"], INTAKE_COUNTS),
        (os.environ["DEADLINE_PLAN_DB"], PLAN_COUNTS),
    ]
    if agent:
        stores.append((os.environ["DEADLINE_AGENT_DB"], AGENT_COUNTS))
    return {
        table: count(path, query, owner)
        for path, queries in stores
        for table, query in queries.items()
    }


class FullAppDeleteTests(AgentHarness):
    """The combined app deletes intake, scheduling and agent data together."""

    def seed(self, client: TestClient, task_id: str) -> None:
        """Give a workspace data in every store through the public API."""
        self.confirm(assignment(task_id), client=client)
        calendar = (EXAMPLES / "classes.ics").read_bytes()
        client.post(
            "/api/intake/calendar",
            data={"start": WINDOW["start_date"], "timezone": WINDOW["timezone"]},
            files={"file": ("classes.ics", calendar)},
        ).raise_for_status()
        client.put(
            "/api/scheduling/constraints", json={"daily_max_minutes": 240}
        ).raise_for_status()
        self.script(
            call("generate_plan"),
            call("propose_progress", {"task_id": task_id, "minutes": 30}, "p"),
            say("Here is a draft; apply the progress when ready."),
        )
        result = self.chat("Plan my day and log half an hour.", client=client)
        client.post(
            f"/api/scheduling/versions/{result['plan']['version_id']}/approve"
        ).raise_for_status()
        # Applying the progress proposal logs work and records a decision.
        (proposal,) = result["proposals"]
        client.post(
            f"/api/agent/proposals/{proposal['id']}/apply",
            json={**WINDOW, "replan": False},
            headers=CSRF,
        ).raise_for_status()

    def test_delete_clears_every_store_for_this_workspace_only(self) -> None:
        """Every owner-keyed row goes; the other workspace keeps everything."""
        other = self.new_client()
        self.seed(self.client, TASK_ID)
        self.seed(other, OTHER_ID)
        mine = self.client.cookies[COOKIE_NAME]
        theirs = other.cookies[COOKIE_NAME]
        self.assertTrue(all(stored(mine).values()), stored(mine))
        before = stored(theirs)

        response = self.client.delete(WORKSPACE, headers=CSRF)

        self.assertEqual(response.status_code, 204)
        self.assertEqual(set(stored(mine).values()), {0}, stored(mine))
        self.assertEqual(stored(theirs), before)
        # The cookie is expired so the next request starts a fresh workspace.
        self.assertIn(f'{COOKIE_NAME}=""', response.headers["set-cookie"])

    def test_rate_limit_rows_survive_delete(self) -> None:
        """Deleting a workspace does not hand back its chat-turn allowance."""
        self.seed(self.client, TASK_ID)
        owner = self.client.cookies[COOKIE_NAME]
        agent_db = os.environ["DEADLINE_AGENT_DB"]
        turns = count(agent_db, TURNS, owner)
        self.assertGreater(turns, 0)
        self.client.delete(WORKSPACE, headers=CSRF).raise_for_status()
        self.assertEqual(count(agent_db, TURNS, owner), turns)

    def test_cross_site_delete_is_refused_and_keeps_data(self) -> None:
        """A browser-marked cross-site delete is a 403 that deletes nothing."""
        self.seed(self.client, TASK_ID)
        owner = self.client.cookies[COOKIE_NAME]
        before = stored(owner)
        response = self.client.delete(
            WORKSPACE, headers={"Sec-Fetch-Site": "cross-site"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(stored(owner), before)

    def test_failed_store_keeps_cookie_and_retry_finishes(self) -> None:
        """A store error is a 503 that leaves the workspace retryable."""
        self.seed(self.client, TASK_ID)
        owner = self.client.cookies[COOKIE_NAME]
        broken = patch.object(
            PlanStore,
            "delete_owner",
            side_effect=sqlite3.OperationalError("database is locked"),
        )
        with broken:
            response = self.client.delete(WORKSPACE, headers=CSRF)
        self.assertEqual(response.status_code, 503)
        self.assertIn("retry", response.json()["detail"].lower())
        # Intake data is deleted last, so it is still there to retry against,
        # and the cookie still names the same workspace.
        self.assertGreater(stored(owner)["intake_tasks"], 0)
        self.assertEqual(self.client.cookies[COOKIE_NAME], owner)
        self.client.delete(WORKSPACE, headers=CSRF).raise_for_status()
        self.assertEqual(set(stored(owner).values()), {0})


class IdentityDeleteTests(AgentHarness):
    """In sign-in mode the signed-in user's data is deleted in every store."""

    HEADER = "X-Forwarded-Email"
    SECRET = "s" * 32

    def setUp(self) -> None:
        """Turn on identity mode on top of the isolated harness."""
        super().setUp()
        environment = patch.dict(
            os.environ,
            DEADLINE_IDENTITY_HEADER=self.HEADER,
            DEADLINE_IDENTITY_SECRET=self.SECRET,
        )
        environment.start()
        self.addCleanup(environment.stop)

    def signed_in(self, email: str) -> TestClient:
        """Open a session the proxy marked as ``email``."""
        client = TestClient(app, headers={self.HEADER: email, **CSRF})
        self.addCleanup(client.close)
        return client

    def test_delete_uses_the_signed_in_owner(self) -> None:
        """Alice's delete clears Alice's stores and leaves Bob's alone."""
        alice, bob = self.signed_in("alice@x.edu"), self.signed_in("bob@x.edu")
        for client, task_id in ((alice, TASK_ID), (bob, OTHER_ID)):
            self.confirm(assignment(task_id), client=client)
            client.put(
                "/api/scheduling/constraints", json={"daily_max_minutes": 240}
            ).raise_for_status()
            self.script(say("Noted."))
            self.chat("Hello", client=client)
        alice_owner = owner_for("alice@x.edu", self.SECRET)
        bob_owner = owner_for("bob@x.edu", self.SECRET)
        before = stored(bob_owner)

        alice.delete(WORKSPACE).raise_for_status()

        self.assertEqual(set(stored(alice_owner).values()), {0})
        self.assertEqual(stored(bob_owner), before)


class SchedulingAppDeleteTests(unittest.TestCase):
    """Served alone, the scheduling app deletes scheduling and intake data."""

    def setUp(self) -> None:
        """Isolate both databases and freeze the planning clock."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(folder.name) / "workspace.sqlite3"),
            DEADLINE_PLAN_DB=str(Path(folder.name) / "plans.sqlite3"),
        )
        environment.start()
        self.addCleanup(environment.stop)
        overrides = patch.dict(
            scheduling_app.dependency_overrides, {planning_time: lambda: NOW}
        )
        overrides.start()
        self.addCleanup(overrides.stop)
        self.client = TestClient(scheduling_app)
        self.addCleanup(self.client.close)

    def test_delete_clears_plans_limits_and_intake(self) -> None:
        """Drafts, approvals, limits and assignments all go."""
        self.client.post(
            "/api/intake/confirm",
            json={"timezone": WINDOW["timezone"], "tasks": [assignment()]},
        ).raise_for_status()
        self.client.put(
            "/api/scheduling/constraints", json={"daily_max_minutes": 240}
        ).raise_for_status()
        draft = self.client.post("/api/scheduling/preview", json=WINDOW)
        draft.raise_for_status()
        version = draft.json()["version_id"]
        self.client.post(
            f"/api/scheduling/versions/{version}/approve"
        ).raise_for_status()
        # Once the first session has ended, a check-in is stored for it.
        first = draft.json()["result"]["sessions"][0]
        later = NOW + timedelta(days=3)
        scheduling_app.dependency_overrides[planning_time] = lambda: later
        self.client.post(
            f"/api/scheduling/versions/{version}/checkins",
            json={
                "task_id": first["task_id"],
                "start": first["start"],
                "outcome": "missed",
            },
        ).raise_for_status()
        owner = self.client.cookies[COOKIE_NAME]
        seeded = stored(owner, agent=False)
        for table in ("intake_tasks", "plan_versions", "workspace_constraints"):
            self.assertGreater(seeded[table], 0, table)
        checkins = "SELECT COUNT(*) FROM session_checkins WHERE owner=?"
        plans = os.environ["DEADLINE_PLAN_DB"]
        self.assertEqual(count(plans, checkins, owner), 1)

        self.client.delete(WORKSPACE).raise_for_status()

        self.assertEqual(set(stored(owner, agent=False).values()), {0})
        self.assertEqual(count(plans, checkins, owner), 0)

    def test_store_error_is_a_retryable_503(self) -> None:
        """A failing plan store keeps the intake records and the cookie."""
        self.client.post(
            "/api/intake/confirm",
            json={"timezone": WINDOW["timezone"], "tasks": [assignment()]},
        ).raise_for_status()
        owner = self.client.cookies[COOKIE_NAME]
        broken = patch.object(
            PlanStore, "delete_owner", side_effect=sqlite3.OperationalError("locked")
        )
        with broken:
            response = self.client.delete(WORKSPACE)
        self.assertEqual(response.status_code, 503)
        tasks = INTAKE_COUNTS["intake_tasks"]
        self.assertGreater(count(os.environ["DEADLINE_DB"], tasks, owner), 0)
        self.assertEqual(self.client.cookies[COOKIE_NAME], owner)
