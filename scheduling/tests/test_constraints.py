"""Tests for student-declared daily limits and blocked periods."""

import os
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from intake.api import COOKIE_NAME
from scheduling.api import app, planning_time
from scheduling.constraints import BlockedTime, StudentConstraints, apply_constraints
from scheduling.models import BusyInterval, ScheduleRequest, Task
from scheduling.plan_store import PlanStore, StaleConstraintsError
from scheduling.solver import SolveResult, solve_schedule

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

    def test_update_reads_and_writes_in_one_transaction(self) -> None:
        """A change function sees the latest saved limits and bumps the revision."""
        with tempfile.TemporaryDirectory() as folder:
            store = PlanStore(Path(folder) / "plans.sqlite3")
            self.assertEqual(store.constraints_revision("alice"), 0)
            store.save_constraints("alice", StudentConstraints(daily_max_minutes=60))
            _, revision = store.update_constraints(
                "alice",
                lambda now: StudentConstraints(
                    daily_max_minutes=now.daily_max_minutes,
                    blocked=(BlockedTime.model_validate(EVENING),),
                ),
            )
            self.assertEqual(revision, 2)
            saved = store.constraints("alice")
            assert saved is not None
            self.assertEqual(saved.daily_max_minutes, 60)
            self.assertEqual(len(saved.blocked), 1)
            with self.assertRaises(StaleConstraintsError):
                store.update_constraints("alice", lambda now: now, expected_revision=1)
            self.assertEqual(store.constraints_revision("alice"), 2)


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
        self.assertEqual(
            response.json(),
            {
                "daily_max_minutes": None,
                "blocked": [],
                "study_start": None,
                "study_end": None,
                "rest": {
                    "days_off": [],
                    "meals": [],
                    "no_study_after": None,
                    "no_study_before": None,
                },
                "revision": 0,
            },
        )

    def test_stale_limits_save_is_refused_and_keeps_the_newer_edit(self) -> None:
        """Two tabs saving from the same revision: the second gets a calm 409."""
        first = self.client.put(CONSTRAINTS, json={"daily_max_minutes": 120})
        self.assertEqual(first.json()["revision"], 1)
        # Tab A and tab B both loaded revision 1; A saves, then B tries.
        tab_a = self.client.put(
            CONSTRAINTS, json={"daily_max_minutes": 90, "revision": 1}
        )
        self.assertEqual(tab_a.json()["revision"], 2)
        tab_b = self.client.put(CONSTRAINTS, json={"blocked": [EVENING], "revision": 1})
        self.assertEqual(tab_b.status_code, 409, tab_b.text)
        self.assertIn("changed in another tab", tab_b.json()["detail"])
        latest = self.client.get(CONSTRAINTS).json()
        self.assertEqual((latest["daily_max_minutes"], latest["blocked"]), (90, []))
        self.assertEqual(latest["revision"], 2)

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


class ConstraintReviewTests(ConstraintApiTests):  # reuses the HTTP fixtures
    """Regressions from review: races, extreme dates and strict values."""

    def test_constraints_changed_mid_solve_leave_the_draft_stale(self) -> None:
        """A draft solved under old limits cannot be approved under new ones."""
        self.confirm()
        real = solve_schedule

        def solve_then_block(request: ScheduleRequest) -> SolveResult:
            result = real(request)
            self.put({"blocked": [EVENING]})
            return result

        with patch("scheduling.api.solve_schedule", side_effect=solve_then_block):
            version = self.preview()["version_id"]
        response = self.client.post(f"/api/scheduling/versions/{version}/approve")
        self.assertEqual(response.status_code, 409)

    def test_extreme_datetimes_are_rejected_when_saved(self) -> None:
        """Instants that overflow in UTC are a 422, not a later 500."""
        for start, end in (
            ("9999-12-31T20:00:00-05:00", "9999-12-31T21:00:00-05:00"),
            ("0001-01-01T00:00:00+05:00", "0001-01-01T01:00:00+05:00"),
        ):
            with self.subTest(start=start):
                response = self.client.put(
                    CONSTRAINTS, json={"blocked": [{"start": start, "end": end}]}
                )
                self.assertEqual(response.status_code, 422)
        self.confirm()
        self.preview()

    def test_daily_limit_is_a_strict_integer(self) -> None:
        """Booleans and numeric strings are not silently coerced."""
        for value in (False, True, "60"):
            with self.subTest(value=value):
                response = self.client.put(
                    CONSTRAINTS, json={"daily_max_minutes": value}
                )
                self.assertEqual(response.status_code, 422)

    def test_limits_on_count_and_span(self) -> None:
        """Exactly 14 days and 50 periods are accepted; more is rejected."""
        day = timedelta(days=14)
        start = datetime(2026, 11, 25, tzinfo=UTC)
        ok = {"start": start.isoformat(), "end": (start + day).isoformat()}
        self.assertEqual(
            self.client.put(CONSTRAINTS, json={"blocked": [ok]}).status_code, 200
        )
        many = [
            {
                "start": (start + timedelta(hours=i)).isoformat(),
                "end": (start + timedelta(hours=i, minutes=30)).isoformat(),
            }
            for i in range(51)
        ]
        self.assertEqual(
            self.client.put(CONSTRAINTS, json={"blocked": many[:50]}).status_code, 200
        )
        self.assertEqual(
            self.client.put(CONSTRAINTS, json={"blocked": many}).status_code, 422
        )

    def test_fingerprint_ignores_the_offset_spelling(self) -> None:
        """The same instant written with a different offset is not a change."""
        utc = StudentConstraints.model_validate({"blocked": [EVENING]})
        local = StudentConstraints.model_validate(
            {
                "blocked": [
                    {
                        "start": "2026-11-25T09:00:00-05:00",
                        "end": "2026-11-25T10:00:00-05:00",
                    }
                ]
            }
        )
        self.assertEqual(utc.fingerprint(), local.fingerprint())

    def test_clearing_constraints_drops_the_cap_on_replan(self) -> None:
        """Saving {} after a limit removes it for the next replan."""
        self.confirm(due="2026-11-26T13:00:00")
        self.put({"daily_max_minutes": 60})
        version = self.preview()["version_id"]
        self.put({})
        response = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=PREVIEW
        )
        response.raise_for_status()
        store = PlanStore(Path(os.environ["DEADLINE_PLAN_DB"]))
        replanned = store.get(
            self.client.cookies[COOKIE_NAME], response.json()["version_id"]
        )
        assert replanned is not None
        self.assertIsNone(replanned.request.daily_max_minutes)
