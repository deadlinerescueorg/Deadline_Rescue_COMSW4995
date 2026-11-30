"""Tests for student-declared daily limits and blocked periods."""

import os
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from scheduling.api import app, planning_time
from scheduling.constraints import BlockedTime, StudentConstraints, apply_constraints
from scheduling.models import BusyInterval, ScheduleRequest, Task
from scheduling.plan_store import PlanStore

ZONE = "America/New_York"
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
PREVIEW = {"start_date": "2026-11-25", "timezone": ZONE}
CONSTRAINTS = "/api/scheduling/constraints"
TASK_ID = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
EVENING = {"start": "2026-11-25T14:00:00Z", "end": "2026-11-25T15:00:00Z"}


def assignment(
    due: str = "2026-11-25T13:00:00", minutes: int = 90
) -> dict[str, object]:
    """Build one intake confirmation entry due on the first planning day."""
    return {
        "id": TASK_ID,
        "title": "Lab report",
        "course": "CHEM 101",
        "due": due,
        "minutes": minutes,
        "priority": "normal",
        "source": "assignment.pdf",
        "page": 1,
        "excerpt": "Submit the lab report.",
    }


class ConstraintModelTests(unittest.TestCase):
    """Validate the declared constraint schema and its effect on requests."""

    def test_rejects_reversed_long_and_misaligned_limits(self) -> None:
        """Only well-formed periods and whole-block daily limits are accepted."""
        start = datetime(2026, 11, 25, 22, tzinfo=UTC)
        with self.assertRaises(ValidationError):
            BlockedTime(start=start, end=start)
        with self.assertRaises(ValidationError):
            BlockedTime(start=start, end=start + timedelta(days=15))
        with self.assertRaises(ValidationError):
            StudentConstraints(daily_max_minutes=45)
        with self.assertRaises(ValidationError):
            StudentConstraints(daily_max_minutes=-30)
        with self.assertRaises(ValidationError):
            StudentConstraints.model_validate(
                {
                    "blocked": [
                        {"start": "2026-11-25T22:00:00", "end": "2026-11-25T23:00"}
                    ]
                }
            )

    def test_fingerprint_ignores_block_order_and_labels(self) -> None:
        """Equivalent constraints hash the same regardless of presentation."""
        first = BlockedTime(
            start=datetime(2026, 11, 25, 22, tzinfo=UTC),
            end=datetime(2026, 11, 25, 23, tzinfo=UTC),
            label="Dinner",
        )
        second = BlockedTime(
            start=datetime(2026, 11, 26, 22, tzinfo=UTC),
            end=datetime(2026, 11, 26, 23, tzinfo=UTC),
        )
        one = StudentConstraints(blocked=(first, second))
        two = StudentConstraints(
            blocked=(second, first.model_copy(update={"label": ""}))
        )
        self.assertEqual(one.fingerprint(), two.fingerprint())
        self.assertNotEqual(
            one.fingerprint(), StudentConstraints(daily_max_minutes=60).fingerprint()
        )
        self.assertTrue(StudentConstraints().is_empty)
        self.assertFalse(one.is_empty)

    def test_apply_adds_busy_time_and_daily_limit(self) -> None:
        """Blocked periods join existing busy time and the limit is replaced."""
        existing = BusyInterval(
            datetime(2026, 11, 25, 18, tzinfo=UTC),
            datetime(2026, 11, 25, 19, tzinfo=UTC),
        )
        request = ScheduleRequest(
            start_date=date(2026, 11, 25),
            timezone=ZONE,
            now=NOW,
            tasks=(Task("a", datetime(2026, 11, 26, tzinfo=UTC), 60),),
            busy=(existing,),
            daily_max_minutes=240,
        )
        block = BlockedTime.model_validate(EVENING)
        applied = apply_constraints(
            request, StudentConstraints(daily_max_minutes=60, blocked=(block,))
        )
        self.assertEqual(applied.busy, (existing, BusyInterval(block.start, block.end)))
        self.assertEqual(applied.daily_max_minutes, 60)
        self.assertEqual(applied.tasks, request.tasks)


class ConstraintStoreTests(unittest.TestCase):
    """Persist constraints per workspace in the scheduling sidecar."""

    def test_round_trip_and_owner_isolation(self) -> None:
        """Each workspace reads only its own saved limits."""
        with tempfile.TemporaryDirectory() as folder:
            store = PlanStore(Path(folder) / "plans.sqlite3")
            self.assertIsNone(store.constraints("alice"))
            saved = StudentConstraints(daily_max_minutes=120)
            store.save_constraints("alice", saved)
            store.save_constraints("alice", StudentConstraints(daily_max_minutes=90))
            self.assertEqual(
                store.constraints("alice"), StudentConstraints(daily_max_minutes=90)
            )
            self.assertIsNone(store.constraints("bob"))
            with self.assertRaises(ValueError):
                store.save_constraints(" ", saved)


class ConstraintApiTests(unittest.TestCase):
    """Exercise declared constraints through the combined HTTP app."""

    def setUp(self) -> None:
        """Use a fixed server clock and isolated databases."""
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        environment = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(self.folder.name) / "workspace.sqlite3"),
            DEADLINE_PLAN_DB=str(Path(self.folder.name) / "plans.sqlite3"),
        )
        environment.start()
        self.addCleanup(environment.stop)
        clock = patch.dict(app.dependency_overrides, {planning_time: lambda: NOW})
        clock.start()
        self.addCleanup(clock.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def confirm(self, **changes: object) -> None:
        """Save the single assignment with any field overrides."""
        task = assignment() | changes
        self.client.post(
            "/api/intake/confirm", json={"timezone": ZONE, "tasks": [task]}
        ).raise_for_status()

    def preview(self) -> dict[str, object]:
        """Generate a draft from the current workspace."""
        response = self.client.post("/api/scheduling/preview", json=PREVIEW)
        response.raise_for_status()
        result: dict[str, object] = response.json()
        return result

    def put(self, body: dict[str, object]) -> None:
        """Replace the workspace constraints."""
        self.client.put(CONSTRAINTS, json=body).raise_for_status()

    def test_defaults_to_no_constraints(self) -> None:
        """A new workspace reports no limit and no blocked time."""
        response = self.client.get(CONSTRAINTS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"daily_max_minutes": None, "blocked": []})

    def test_invalid_constraints_are_rejected(self) -> None:
        """Malformed bodies return 422 and leave stored constraints unchanged."""
        for body in (
            {"daily_max_minutes": 45},
            {"blocked": [{"start": EVENING["end"], "end": EVENING["start"]}]},
            {"unexpected": True},
        ):
            with self.subTest(body=body):
                response = self.client.put(CONSTRAINTS, json=body)
                self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get(CONSTRAINTS).json()["daily_max_minutes"], None)

    def test_blocked_time_moves_sessions(self) -> None:
        """Declared lost time is treated as busy by the solver and validator."""
        self.confirm()
        self.put({"blocked": [EVENING | {"label": "Lost the morning"}]})
        result = self.preview()["result"]
        assert isinstance(result, dict)
        self.assertEqual(result["status"], "feasible")
        starts = [session["start"] for session in result["sessions"]]
        self.assertEqual(len(starts), 3)
        self.assertTrue(all(start >= EVENING["end"] for start in starts))

    def test_daily_limit_can_make_work_infeasible(self) -> None:
        """A limit below the work due today yields a proven infeasible result."""
        self.confirm()
        self.put({"daily_max_minutes": 60})
        result = self.preview()
        assert isinstance(result["result"], dict)
        self.assertEqual(result["result"]["status"], "infeasible")
        self.assertIsNone(result["version_id"])

    def test_changing_constraints_makes_approval_stale(self) -> None:
        """Editing limits blocks approval and export until the student replans."""
        self.confirm()
        version = self.preview()["version_id"]
        base = f"/api/scheduling/versions/{version}"
        self.client.post(base + "/approve").raise_for_status()
        self.assertEqual(self.client.get(base + "/calendar.ics").status_code, 200)
        self.put({"blocked": [EVENING]})
        self.assertEqual(self.client.get(base + "/calendar.ics").status_code, 409)
        latest = self.client.get("/api/scheduling/versions/latest-approved").json()
        self.assertTrue(latest["plan"]["inputs_changed"])
        replan = self.client.post(base + "/replan", json=PREVIEW)
        replan.raise_for_status()
        moved = replan.json()["changes"]["moved"]
        self.assertEqual(len(moved), 2)
        new_base = f"/api/scheduling/versions/{replan.json()['version_id']}"
        self.client.post(new_base + "/approve").raise_for_status()
        self.assertEqual(self.client.get(new_base + "/calendar.ics").status_code, 200)

    def test_clearing_constraints_restores_existing_fingerprint(self) -> None:
        """Saving empty constraints keeps versions created without them current."""
        self.confirm()
        version = self.preview()["version_id"]
        self.put({})
        response = self.client.post(f"/api/scheduling/versions/{version}/approve")
        self.assertEqual(response.status_code, 200)

    def test_replan_uses_the_declared_daily_limit(self) -> None:
        """A replan after a new limit enforces it instead of the baseline's."""
        self.confirm(due="2026-11-26T13:00:00")
        version = self.preview()["version_id"]
        self.put({"daily_max_minutes": 60})
        response = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=PREVIEW
        )
        response.raise_for_status()
        sessions = response.json()["result"]["sessions"]
        today = [s for s in sessions if s["start"] < "2026-11-26T05:00:00Z"]
        self.assertEqual(len(sessions), 3)
        self.assertLessEqual(len(today), 2)

    def test_constraints_are_isolated_between_workspaces(self) -> None:
        """Another browser workspace neither sees nor inherits the limits."""
        self.put({"daily_max_minutes": 60})
        other = TestClient(app)
        self.addCleanup(other.close)
        self.assertIsNone(other.get(CONSTRAINTS).json()["daily_max_minutes"])
