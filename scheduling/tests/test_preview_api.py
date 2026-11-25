"""HTTP tests for generating workspace-scoped scheduling drafts."""

import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from scheduling.api import app, planning_time
from scheduling.solver import SolveResult, SolveStatus

ZONE = "America/New_York"
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
PREVIEW = {"start_date": "2026-11-25", "timezone": ZONE}
ASSIGNMENT_ID = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
OUTSIDE_ID = "43c1c4f4-5bd4-44a0-abfa-795e77d78002"
CALENDAR = (
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Scheduling Test//EN\r\n"
    b"BEGIN:VEVENT\r\nUID:busy\r\nDTSTAMP:20261125T140000Z\r\n"
    b"DTSTART:20261125T143000Z\r\nDTEND:20261125T150000Z\r\n"
    b"END:VEVENT\r\nEND:VCALENDAR\r\n"
)


def task(task_id: str, due: str) -> dict[str, str | int]:
    """Build the existing intake confirmation payload for one assignment."""
    return {
        "id": task_id,
        "title": "Lab report",
        "course": "CHEM 101",
        "due": due,
        "minutes": 90,
        "priority": "normal",
        "source": "assignment.pdf",
        "page": 1,
        "excerpt": "Private source passage",
    }


class PreviewApiTests(unittest.TestCase):
    """Run the combined app against an isolated SQLite workspace."""

    def setUp(self) -> None:
        """Use a fixed server clock and a database created for each test."""
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        environment = patch.dict(
            os.environ, DEADLINE_DB=str(Path(self.folder.name) / "workspace.sqlite3")
        )
        environment.start()
        self.addCleanup(environment.stop)
        clock = patch.dict(app.dependency_overrides, {planning_time: lambda: NOW})
        clock.start()
        self.addCleanup(clock.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def confirm(self, *tasks: dict[str, str | int]) -> None:
        """Save reviewed intake assignments in the current workspace."""
        self.client.post(
            "/api/intake/confirm", json={"timezone": ZONE, "tasks": tasks}
        ).raise_for_status()

    def test_preview_uses_confirmed_tasks_and_busy_times(self) -> None:
        """Return an effective schedule based on the workspace's stored input."""
        self.confirm(
            task(ASSIGNMENT_ID, "2026-11-25T11:00:00"),
            task(OUTSIDE_ID, "2026-12-12T11:00:00"),
        )
        self.client.post(
            "/api/intake/calendar",
            data={"timezone": ZONE, "start": PREVIEW["start_date"]},
            files={"file": ("classes.ics", CALENDAR, "text/calendar")},
        ).raise_for_status()
        response = self.client.post("/api/scheduling/preview", json=PREVIEW)
        self.assertEqual(response.status_code, 200)
        preview = response.json()
        self.assertEqual(preview["start_date"], PREVIEW["start_date"])
        self.assertEqual(preview["timezone"], ZONE)
        self.assertEqual(preview["excluded_task_ids"], [OUTSIDE_ID])
        self.assertEqual(preview["result"]["status"], "feasible")
        sessions = preview["result"]["sessions"]
        self.assertEqual([item["task_id"] for item in sessions], [ASSIGNMENT_ID] * 3)
        self.assertEqual(
            [datetime.fromisoformat(item["start"]) for item in sessions],
            [NOW, NOW.replace(hour=15), NOW.replace(hour=15, minute=30)],
        )
        self.assertNotIn("Private source passage", response.text)

    def test_preview_is_isolated_between_browser_workspaces(self) -> None:
        """Another browser session receives only its own saved inputs."""
        self.confirm(task(ASSIGNMENT_ID, "2026-11-25T11:00:00"))
        with TestClient(app) as other:
            response = other.post("/api/scheduling/preview", json=PREVIEW)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"]["sessions"], [])
        self.assertNotIn(ASSIGNMENT_ID, response.text)

    def test_does_not_take_client_supplied_workspace_or_clock(self) -> None:
        """Reject request fields reserved for the server."""
        for field, value in (("owner", "workspace-a"), ("now", NOW.isoformat())):
            with self.subTest(field=field):
                response = self.client.post(
                    "/api/scheduling/preview", json={**PREVIEW, field: value}
                )
                self.assertEqual(response.status_code, 422)

    def test_invalid_time_zone_returns_a_client_error(self) -> None:
        """Malformed settings do not trigger an unhandled scheduler error."""
        response = self.client.post(
            "/api/scheduling/preview", json={**PREVIEW, "timezone": "Invalid/Zone"}
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("IANA time zone", response.json()["detail"])

    def test_solver_timeout_stays_unresolved_in_the_response(self) -> None:
        """Preserve the distinction between a timeout and a proven infeasibility."""
        with patch(
            "scheduling.api.solve_schedule",
            return_value=SolveResult(SolveStatus.UNRESOLVED, "UNKNOWN"),
        ):
            response = self.client.post("/api/scheduling/preview", json=PREVIEW)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["result"],
            {
                "status": "unresolved",
                "solver_status": "UNKNOWN",
                "sessions": [],
                "violations": [],
            },
        )
