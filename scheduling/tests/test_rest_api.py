"""HTTP tests for rest rules: storage, revisions, plans and "allow this once"."""

import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from scheduling.api import app, planning_time
from scheduling.constraints import RestSettings, StudentConstraints

ZONE = "America/New_York"
NEW_YORK = ZoneInfo(ZONE)
# Wednesday, Nov 25, 2026, 9:00 AM in New York.
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
PREVIEW = {"start_date": "2026-11-25", "timezone": ZONE}
CONSTRAINTS = "/api/scheduling/constraints"
REST = "/api/scheduling/constraints/rest"
TASK_ID = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
NO_REST: dict[str, Any] = {
    "days_off": [],
    "meals": [],
    "no_study_after": None,
    "no_study_before": None,
}
# From 9 AM only 11:30 to noon is left before a 1 PM deadline.
TIGHT = {
    "meals": [{"start": "12:00", "end": "13:00"}],
    "no_study_before": "11:30",
}


def assignment(due: str = "2026-11-25T13:00:00", minutes: int = 90) -> dict[str, Any]:
    """Build one intake confirmation entry."""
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


def local_start(session: dict[str, Any]) -> datetime:
    """Return a session's start in New York time."""
    return datetime.fromisoformat(session["start"]).astimezone(NEW_YORK)


class RestSettingsModelTests(unittest.TestCase):
    """The stored form keeps old records and fingerprints working."""

    def test_records_saved_before_rest_rules_still_read_and_hash_alike(self) -> None:
        """An old JSON row has no rest rules and the same fingerprint as before."""
        old = StudentConstraints.model_validate_json(
            '{"daily_max_minutes": 120, "blocked": []}'
        )
        self.assertTrue(old.rest.is_empty)
        data = {"daily_max_minutes": 120, "blocked": []}
        before = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        self.assertEqual(old.fingerprint(), before)

    def test_equivalent_rest_settings_hash_alike(self) -> None:
        """Order and repeats do not change what is fingerprinted."""
        one = StudentConstraints(
            rest=RestSettings.model_validate(
                {"days_off": ["sunday", "saturday", "sunday"]}
            )
        )
        two = StudentConstraints(
            rest=RestSettings.model_validate({"days_off": ["saturday", "sunday"]})
        )
        self.assertEqual(one.rest.days_off, ("saturday", "sunday"))
        self.assertEqual(one.fingerprint(), two.fingerprint())
        self.assertNotEqual(one.fingerprint(), StudentConstraints().fingerprint())


class RestApiTests(unittest.TestCase):
    """Exercise rest rules through the combined HTTP app."""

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

    def preview(self, **body: object) -> dict[str, Any]:
        """Generate a draft from the current workspace."""
        response = self.client.post("/api/scheduling/preview", json=PREVIEW | body)
        response.raise_for_status()
        result: dict[str, Any] = response.json()
        return result

    def save_rest(self, body: dict[str, Any]) -> dict[str, Any]:
        """Replace the rest rules and return the saved record."""
        response = self.client.put(REST, json=body)
        response.raise_for_status()
        saved: dict[str, Any] = response.json()
        return saved

    def test_rest_defaults_off_and_round_trips(self) -> None:
        """Rest starts off and saves in a tidy, normalized form."""
        self.assertEqual(self.client.get(CONSTRAINTS).json()["rest"], NO_REST)
        saved = self.save_rest(
            {
                "days_off": ["sunday", "saturday"],
                "meals": [
                    {"start": "18:00", "end": "19:00"},
                    {"start": "12:00", "end": "13:00"},
                ],
                "no_study_after": "22:00",
                "revision": 0,
            }
        )
        expected = {
            "days_off": ["saturday", "sunday"],
            "meals": [
                {"start": "12:00", "end": "13:00"},
                {"start": "18:00", "end": "19:00"},
            ],
            "no_study_after": "22:00",
            "no_study_before": None,
        }
        self.assertEqual(saved["rest"], expected)
        self.assertEqual(saved["revision"], 1)
        latest = self.client.get(CONSTRAINTS).json()
        self.assertEqual((latest["rest"], latest["revision"]), (expected, 1))

    def test_stale_rest_save_is_refused_and_keeps_the_newer_edit(self) -> None:
        """Two tabs editing rest from one revision: the second gets a calm 409."""
        self.save_rest({"days_off": ["sunday"], "revision": 0})
        stale = self.client.put(REST, json={"days_off": ["friday"], "revision": 0})
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertIn("changed in another tab", stale.json()["detail"])
        latest = self.client.get(CONSTRAINTS).json()
        self.assertEqual(latest["rest"]["days_off"], ["sunday"])
        self.assertEqual(latest["revision"], 1)

    def test_limits_and_rest_share_one_revision_and_keep_each_other(self) -> None:
        """Saving limits keeps rest, saving rest keeps limits, both revision-checked."""
        self.save_rest({"days_off": ["sunday"], "revision": 0})
        limits = self.client.put(
            CONSTRAINTS, json={"daily_max_minutes": 120, "revision": 1}
        )
        limits.raise_for_status()
        self.assertEqual(limits.json()["rest"]["days_off"], ["sunday"])
        self.assertEqual(limits.json()["revision"], 2)
        stale = self.client.put(REST, json={"days_off": [], "revision": 1})
        self.assertEqual(stale.status_code, 409)
        rest = self.save_rest({"no_study_after": "21:30", "revision": 2})
        self.assertEqual(rest["daily_max_minutes"], 120)
        self.assertEqual(rest["rest"]["days_off"], [])
        self.assertEqual(rest["revision"], 3)
        # A limits body that does carry rest replaces it too.
        both = self.client.put(CONSTRAINTS, json={"rest": NO_REST, "revision": 3})
        self.assertEqual(both.json()["rest"], NO_REST)

    def test_invalid_rest_rules_are_rejected(self) -> None:
        """Malformed rest rules return 422 and leave the saved rules unchanged."""
        week = ["monday", "tuesday", "wednesday", "thursday", "friday"]
        for body in (
            {"days_off": [*week, "saturday", "sunday"]},
            {"days_off": ["someday"]},
            {"meals": [{"start": "12:00", "end": "13:00"}] * 4},
            {
                "meals": [
                    {"start": "12:00", "end": "13:00"},
                    {"start": "12:30", "end": "13:30"},
                ]
            },
            {"meals": [{"start": "13:00", "end": "12:00"}]},
            {"no_study_after": "22:15"},
            {"no_study_after": "00:00"},
            {"no_study_before": "22:00", "no_study_after": "21:00"},
            {"bedtime": "22:00"},
        ):
            with self.subTest(body=body):
                response = self.client.put(REST, json=body)
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.get(CONSTRAINTS).json()["rest"], NO_REST)

    def test_plans_keep_rest_and_say_so(self) -> None:
        """A draft starts no earlier than the earliest study time."""
        self.confirm()
        self.save_rest({"no_study_before": "11:00"})
        preview = self.preview()
        self.assertEqual(preview["result"]["status"], "feasible")
        self.assertFalse(preview["rest_conflict"])
        for session in preview["result"]["sessions"]:
            self.assertGreaterEqual(local_start(session).hour, 11)
        self.assertIn(
            "Your rest is protected: no study before 11:00 AM.",
            preview["explanation"],
        )

    def test_rest_that_does_not_fit_offers_allow_this_once(self) -> None:
        """Rest makes the work not fit; one plan may use rest time, then rules apply."""
        self.confirm()
        self.save_rest(TIGHT)
        blocked = self.preview()
        self.assertEqual(blocked["result"]["status"], "infeasible")
        self.assertTrue(blocked["rest_conflict"])
        self.assertIn("just this once", blocked["explanation"])
        self.assertIn("rest", blocked["explanation"])
        triage = self.preview(triage=True)
        self.assertEqual(triage["result"]["status"], "triage")
        self.assertTrue(triage["rest_conflict"])
        once = self.preview(allow_rest_once=True)
        self.assertEqual(once["result"]["status"], "feasible")
        self.assertFalse(once["rest_conflict"])
        self.assertIn("Just this once, this plan uses 1 hour", once["explanation"])
        approve = self.client.post(
            f"/api/scheduling/versions/{once['version_id']}/approve"
        )
        self.assertEqual(approve.status_code, 200, approve.text)
        restored = self.client.get("/api/scheduling/versions/latest-approved").json()
        self.assertFalse(restored["plan"]["inputs_changed"])
        self.assertEqual(self.preview()["result"]["status"], "infeasible")

    def test_new_day_off_makes_approval_stale_and_replan_names_it(self) -> None:
        """Making today a day off moves today's work and says why."""
        self.confirm(due="2026-11-27T17:00:00")
        first = self.preview()
        version = first["version_id"]
        self.assertTrue(
            any(local_start(s).day == 25 for s in first["result"]["sessions"])
        )
        base = f"/api/scheduling/versions/{version}"
        self.client.post(base + "/approve").raise_for_status()
        self.save_rest({"days_off": ["wednesday"]})
        self.assertEqual(self.client.get(base + "/calendar.ics").status_code, 409)
        replan = self.client.post(base + "/replan", json=PREVIEW)
        replan.raise_for_status()
        body = replan.json()
        self.assertTrue(body["result"]["sessions"])
        self.assertFalse(
            any(local_start(s).day == 25 for s in body["result"]["sessions"])
        )
        self.assertIn("Wednesday is your day off, so this moved", body["explanation"])


if __name__ == "__main__":
    unittest.main()
