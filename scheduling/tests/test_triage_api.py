"""HTTP tests for triage drafts: priorities, labelling, approval and export."""

import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from fastapi.testclient import TestClient
from icalendar import Calendar, Event

from scheduling.api import app, planning_time

ZONE = "America/New_York"
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
PREVIEW = {"start_date": "2026-11-25", "timezone": ZONE}
TRIAGE = {**PREVIEW, "triage": True}
ESSAY = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
QUIZ = "43c1c4f4-5bd4-44a0-abfa-795e77d78002"


def task(task_id: str, title: str, priority: str) -> dict[str, str | int]:
    """Build a 90-minute assignment due 10:30 local time (one free 90 minutes)."""
    return {
        "id": task_id,
        "title": title,
        "course": "CHEM 101",
        "due": "2026-11-25T10:30:00",
        "minutes": 90,
        "priority": priority,
        "source": "assignment.pdf",
        "page": 1,
        "excerpt": "Private source passage",
    }


class TriageApiTests(unittest.TestCase):
    """Run the combined app against an isolated SQLite workspace."""

    def setUp(self) -> None:
        """Confirm two assignments that cannot both fit before 10:30."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(folder.name) / "workspace.sqlite3"),
            DEADLINE_PLAN_DB=str(Path(folder.name) / "plans.sqlite3"),
        )
        environment.start()
        self.addCleanup(environment.stop)
        clock = patch.dict(app.dependency_overrides, {planning_time: lambda: NOW})
        clock.start()
        self.addCleanup(clock.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.client.post(
            "/api/intake/confirm",
            json={
                "timezone": ZONE,
                "tasks": [task(ESSAY, "Essay", "high"), task(QUIZ, "Quiz", "low")],
            },
        ).raise_for_status()

    def preview(self, body: dict[str, Any]) -> dict[str, Any]:
        """Request a draft and return the decoded response."""
        response = self.client.post("/api/scheduling/preview", json=body)
        response.raise_for_status()
        return cast("dict[str, Any]", response.json())

    def test_infeasible_by_default_and_labelled_triage_on_request(self) -> None:
        """Triage is opt-in, never presented as complete, and saved as a draft."""
        plain = self.preview(PREVIEW)
        self.assertEqual(plain["result"]["status"], "infeasible")
        self.assertIsNone(plain["version_id"])

        triage = self.preview(TRIAGE)
        result = triage["result"]
        self.assertEqual(result["status"], "triage")
        self.assertEqual({s["task_id"] for s in result["sessions"]}, {ESSAY})
        self.assertEqual(
            result["shortfalls"],
            [
                {
                    "task_id": QUIZ,
                    "importance": "low",
                    "remaining_minutes": 90,
                    "planned_minutes": 0,
                    "missing_blocks": 3,
                }
            ],
        )
        self.assertTrue(triage["version_id"])
        history = self.client.get("/api/intake/workspace").json()["plans"][0]
        self.assertEqual(history["shortfalls"], result["shortfalls"])
        self.assertEqual(history["start_date"], PREVIEW["start_date"])
        self.assertIn("Quiz is skipped", history["explanation"])
        self.assertTrue(
            triage["explanation"].startswith(
                "Everything important fits. Quiz is skipped. Here's why: "
            )
        )

    def test_triage_drafts_approve_restore_and_export_like_any_draft(self) -> None:
        """Approval and .ics export work; summaries stay the assignment titles."""
        version = self.preview(TRIAGE)["version_id"]
        path = f"/api/scheduling/versions/{version}"
        self.client.post(path + "/approve").raise_for_status()
        restored = self.client.get("/api/scheduling/versions/latest-approved")
        restored.raise_for_status()
        plan = restored.json()["plan"]
        self.assertEqual(plan["version_id"], version)
        self.assertEqual([s["task_id"] for s in plan["shortfalls"]], [QUIZ])
        self.assertIn("Quiz is skipped", plan["explanation"])
        calendar = self.client.get(path + "/calendar.ics")
        calendar.raise_for_status()
        events = cast(
            "list[Event]", Calendar.from_ical(calendar.content).walk("VEVENT")
        )
        self.assertEqual([str(event["SUMMARY"]) for event in events], ["Essay"])

    def test_priority_edits_change_what_triage_cuts(self) -> None:
        """Editing priority stales the draft; a rerun protects the new priority."""
        version = self.preview(TRIAGE)["version_id"]
        for task_id, priority in ((ESSAY, "low"), (QUIZ, "high")):
            response = self.client.patch(
                f"/api/intake/tasks/{task_id}", json={"priority": priority}
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["priority"], priority)
        stale = self.client.post(f"/api/scheduling/versions/{version}/approve")
        self.assertEqual(stale.status_code, 409)
        rerun = self.preview(TRIAGE)["result"]
        self.assertEqual({s["task_id"] for s in rerun["sessions"]}, {QUIZ})
        self.assertEqual([s["task_id"] for s in rerun["shortfalls"]], [ESSAY])

    def test_priority_edits_are_validated_and_scoped(self) -> None:
        """Unknown levels are 422; unknown or other workspaces' tasks are 404."""
        bad = self.client.patch(f"/api/intake/tasks/{ESSAY}", json={"priority": "x"})
        self.assertEqual(bad.status_code, 422)
        extra = self.client.patch(
            f"/api/intake/tasks/{ESSAY}", json={"priority": "low", "title": "x"}
        )
        self.assertEqual(extra.status_code, 422)
        with TestClient(app) as other:
            missing = other.patch(
                f"/api/intake/tasks/{ESSAY}", json={"priority": "low"}
            )
        self.assertEqual(missing.status_code, 404)

    def test_replan_can_ask_for_triage(self) -> None:
        """A replan of a triage draft can stay a triage plan."""
        version = self.preview(TRIAGE)["version_id"]
        response = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=TRIAGE
        )
        response.raise_for_status()
        self.assertEqual(response.json()["result"]["status"], "triage")
        self.assertTrue(response.json()["version_id"])
        plain = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=PREVIEW
        )
        self.assertEqual(plain.json()["result"]["status"], "infeasible")
