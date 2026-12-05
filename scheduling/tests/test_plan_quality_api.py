"""HTTP tests for explanations, study hours, logged work and the replan helper."""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from pydantic import ValidationError

from agent.memory import AgentStore
from agent.tools import ToolContext, VersionArgs, replan
from intake.api import COOKIE_NAME
from intake.api import database as intake_database
from scheduling.api import (
    PreviewRequest,
    app,
    logged_work,
    planning_time,
    replan_request,
    triage_cache_clear,
)
from scheduling.constraints import StudentConstraints, apply_constraints
from scheduling.explain import STATUS_TEXT
from scheduling.intake_adapter import logged_by_day
from scheduling.models import (
    LoggedWork,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.plan_store import PlanStore
from scheduling.solver import SolveResult, SolveStatus, is_night, solve_schedule
from scheduling.validation import ViolationCode, validate_schedule

ZONE = "America/New_York"
# 09:00 local time on the first planning day.
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
PREVIEW = {"start_date": "2026-11-25", "timezone": ZONE}
CONSTRAINTS = "/api/scheduling/constraints"
TASK_ID = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
OTHER_ID = "0b6c1f52-3c0e-4d57-9a3e-5d1f7a2c8e11"
OTHER_ID = "43c1c4f4-5bd4-44a0-abfa-795e77d78002"


def task(
    task_id: str = TASK_ID, due: str = "2026-11-25T11:30:00", minutes: int = 90
) -> dict[str, str | int]:
    """Build one intake confirmation payload."""
    return {
        "id": task_id,
        "title": "Lab report" if task_id == TASK_ID else "Essay",
        "course": "CHEM 101",
        "due": due,
        "minutes": minutes,
        "priority": "normal",
        "source": "assignment.pdf",
        "page": 1,
        "excerpt": "Submit it.",
    }


class PlanQualityApiTests(unittest.TestCase):
    """Run the combined app against isolated SQLite workspaces."""

    def setUp(self) -> None:
        """Use a fixed server clock and fresh databases."""
        # Triage answers are shared by request; tests reuse the same requests.
        triage_cache_clear()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.plan_path = Path(self.folder.name) / "plans.sqlite3"
        environment = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(self.folder.name) / "workspace.sqlite3"),
            DEADLINE_PLAN_DB=str(self.plan_path),
        )
        environment.start()
        self.addCleanup(environment.stop)
        clock = patch.dict(app.dependency_overrides, {planning_time: lambda: NOW})
        clock.start()
        self.addCleanup(clock.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    @property
    def owner(self) -> str:
        """Return the workspace cookie issued to this client."""
        return self.client.cookies[COOKIE_NAME]

    def confirm(self, *tasks: dict[str, str | int]) -> None:
        """Save reviewed intake assignments."""
        self.client.post(
            "/api/intake/confirm", json={"timezone": ZONE, "tasks": tasks}
        ).raise_for_status()

    def preview(self) -> dict[str, Any]:
        """Generate a draft and return the JSON response."""
        response = self.client.post("/api/scheduling/preview", json=PREVIEW)
        response.raise_for_status()
        body: dict[str, Any] = response.json()
        return body

    def block_at(self, start: datetime, end: datetime) -> None:
        """Declare a blocked period through the constraints route."""
        self.client.put(
            CONSTRAINTS,
            json={"blocked": [{"start": start.isoformat(), "end": end.isoformat()}]},
        ).raise_for_status()

    def test_first_draft_has_no_explanation(self) -> None:
        """A feasible first draft needs no explanation."""
        self.confirm(task())
        body = self.preview()
        self.assertEqual(body["result"]["status"], "feasible")
        self.assertIsNone(body["explanation"])

    def test_infeasible_preview_explains_the_capacity_shortfall(self) -> None:
        """The student sees how many minutes are missing before which deadline."""
        self.confirm(task(due="2026-11-25T10:00:00", minutes=120))
        body = self.preview()
        self.assertEqual(body["result"]["status"], "infeasible")
        explanation = str(body["explanation"])
        self.assertIn("Lab report", explanation)
        self.assertIn("needs 120 minutes", explanation)
        self.assertIn("only 60 minutes", explanation)
        self.assertEqual(body["at_risk"], [TASK_ID])

    def test_infeasible_preview_ranks_at_risk_by_missing_time_then_deadline(
        self,
    ) -> None:
        """The task missing the most time leads; ties go to the earlier deadline."""
        self.confirm(
            task(due="2026-11-25T10:00:00", minutes=120),
            task(OTHER_ID, due="2026-11-25T10:00:00", minutes=240),
        )
        body = self.preview()
        self.assertEqual(body["result"]["status"], "infeasible")
        self.assertEqual(body["at_risk"], [OTHER_ID, TASK_ID])

    def test_infeasible_preview_survives_a_failed_at_risk_ranking(self) -> None:
        """The advisory ranking never hides the infeasible answer."""
        self.confirm(task(due="2026-11-25T10:00:00", minutes=120))
        real = solve_schedule

        def flaky(request: ScheduleRequest, *, triage: bool = False) -> SolveResult:
            if triage:
                raise RuntimeError("solver crashed")
            return real(request)

        with (
            patch("scheduling.api.solve_schedule", side_effect=flaky),
            self.assertLogs("scheduling.api", level="ERROR"),
        ):
            body = self.preview()
        self.assertEqual(body["result"]["status"], "infeasible")
        self.assertEqual(body["at_risk"], [])

    def test_feasible_preview_has_nothing_at_risk(self) -> None:
        """No task is singled out when the work fits."""
        self.confirm(task())
        self.assertEqual(self.preview()["at_risk"], [])

    def test_unresolved_preview_says_it_is_not_proof(self) -> None:
        """A timeout is explained as unproven, not as impossible."""
        self.confirm(task())
        with patch(
            "scheduling.api.solve_schedule",
            return_value=SolveResult(SolveStatus.UNRESOLVED, "UNKNOWN"),
        ):
            body = self.preview()
        self.assertEqual(body["explanation"], STATUS_TEXT[SolveStatus.UNRESOLVED])
        self.assertIn("does not prove", str(body["explanation"]))

    def test_replan_explains_each_change_in_one_line(self) -> None:
        """Moved blocks get one line each, with the busy-time reason."""
        self.confirm(task())
        first = self.preview()
        version = first["version_id"]
        self.block_at(NOW, NOW + timedelta(minutes=30))
        response = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=PREVIEW
        )
        response.raise_for_status()
        body = response.json()
        self.assertEqual(body["result"]["status"], "optimal")
        lines = body["explanation"].splitlines()
        changes = body["changes"]
        self.assertEqual(
            len(lines),
            len(changes["moved"]) + len(changes["added"]) + len(changes["removed"]),
        )
        self.assertEqual(len(lines), 1)
        self.assertIn("Lab report: moved from Wed Nov 25 09:00", lines[0])
        self.assertIn("busy or blocked time", lines[0])

    def test_replan_without_changes_has_no_explanation(self) -> None:
        """Nothing to explain when every block stays."""
        self.confirm(task())
        version = self.preview()["version_id"]
        body = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=PREVIEW
        ).json()
        self.assertEqual(body["changes"], {"moved": [], "added": [], "removed": []})
        self.assertIsNone(body["explanation"])

    def test_infeasible_replan_is_explained(self) -> None:
        """An infeasible replan gets the same capacity explanation."""
        self.confirm(task())
        version = self.preview()["version_id"]
        self.block_at(NOW, NOW + timedelta(hours=2))
        body = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=PREVIEW
        ).json()
        self.assertEqual(body["result"]["status"], "infeasible")
        self.assertIn("needs 90 minutes", body["explanation"])

    def test_study_hours_round_trip_and_bound_every_session(self) -> None:
        """Declared local study hours become hard windows the validator checks."""
        self.confirm(task(due="2026-11-27T23:00:00", minutes=600))
        saved = self.client.put(
            CONSTRAINTS, json={"study_start": "10:00", "study_end": "14:00"}
        )
        saved.raise_for_status()
        self.assertEqual(saved.json()["study_start"], "10:00:00")
        self.assertEqual(self.client.get(CONSTRAINTS).json()["study_end"], "14:00:00")
        body = self.preview()
        self.assertEqual(body["result"]["status"], "feasible")
        zone = ZoneInfo(ZONE)
        starts = [
            datetime.fromisoformat(item["start"]).astimezone(zone)
            for item in body["result"]["sessions"]
        ]
        self.assertEqual(len(starts), 20)
        self.assertTrue(all(time(10) <= start.time() < time(14) for start in starts))
        stored = PlanStore(self.plan_path).get(self.owner, str(body["version_id"]))
        assert stored is not None
        outside = Session(
            TASK_ID, NOW + timedelta(hours=10), NOW + timedelta(hours=10, minutes=30)
        )
        codes = {
            issue.code
            for issue in validate_schedule(stored.request, (*stored.sessions, outside))
        }
        self.assertIn(ViolationCode.OUTSIDE_STUDY_WINDOWS, codes)

    def test_invalid_study_hours_are_rejected(self) -> None:
        """Unpaired, misaligned, offset and empty study hours return 422."""
        for body in (
            {"study_start": "09:00"},
            {"study_start": "09:15", "study_end": "17:00"},
            {"study_start": "09:00Z", "study_end": "17:00Z"},
            {"study_start": "09:00", "study_end": "09:00"},
            {"study_start": "nine", "study_end": "17:00"},
        ):
            with self.subTest(body=body):
                response = self.client.put(CONSTRAINTS, json=body)
                self.assertEqual(response.status_code, 422)

    def test_logged_work_today_counts_against_the_daily_limit(self) -> None:
        """Thirty minutes logged today leave one block of a one-hour limit."""
        self.confirm(task(due="2026-11-26T23:00:00", minutes=90))
        self.client.post(
            f"/api/intake/tasks/{TASK_ID}/work",
            json={"entry_id": str(uuid4()), "minutes": 30},
        ).raise_for_status()
        with intake_database() as db:
            db.execute("UPDATE intake_work SET recorded=?", (NOW.isoformat(),))
        self.client.put(CONSTRAINTS, json={"daily_max_minutes": 60}).raise_for_status()
        body = self.preview()
        sessions = body["result"]["sessions"]
        day_end = datetime(2026, 11, 26, 5, tzinfo=UTC)
        today = [s for s in sessions if datetime.fromisoformat(s["start"]) < day_end]
        self.assertEqual((len(sessions), len(today)), (2, 1))
        stored = PlanStore(self.plan_path).get(self.owner, str(body["version_id"]))
        assert stored is not None
        self.assertEqual(
            stored.request.logged_work, (LoggedWork(date(2026, 11, 25), 30),)
        )
        two_today = (
            Session(TASK_ID, NOW, NOW + timedelta(minutes=30)),
            Session(TASK_ID, NOW + timedelta(minutes=30), NOW + timedelta(hours=1)),
        )
        codes = {i.code for i in validate_schedule(stored.request, two_today)}
        self.assertIn(ViolationCode.DAILY_LIMIT, codes)

    def test_logged_work_skips_unreadable_timestamps(self) -> None:
        """Corrupt or naive work timestamps are ignored rather than failing."""
        self.confirm(task())
        self.client.post(
            f"/api/intake/tasks/{TASK_ID}/work",
            json={"entry_id": str(uuid4()), "minutes": 30},
        ).raise_for_status()
        for stamp in ("not a time", "2026-11-25T09:00:00"):
            with self.subTest(stamp=stamp):
                with intake_database() as db:
                    db.execute("UPDATE intake_work SET recorded=?", (stamp,))
                self.assertEqual(logged_work(self.owner), [])

    def test_replan_request_matches_the_solved_replan(self) -> None:
        """The public helper rebuilds exactly the request the route solved."""
        self.confirm(task())
        version = str(self.preview()["version_id"])
        self.block_at(NOW, NOW + timedelta(minutes=30))
        body = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=PREVIEW
        ).json()
        store = PlanStore(self.plan_path)
        stored = store.get(self.owner, body["version_id"])
        assert stored is not None
        plan = replan_request(
            self.owner, version, PreviewRequest.model_validate(PREVIEW), NOW, store
        )
        self.assertEqual(plan.adapted.request, stored.request)
        self.assertEqual(plan.previous.version_id, version)
        self.assertEqual(plan.solved.revision, stored.input_revision)

    def test_replan_request_uses_current_links_not_the_baselines(self) -> None:
        """Saved links (stage order) are the source of truth for a replan.

        A baseline solved with a link the workspace no longer has replans
        without it, instead of failing.
        """
        self.confirm(task(), task(OTHER_ID, due="2026-11-25T11:00:00", minutes=30))
        version = str(self.preview()["version_id"])
        store = PlanStore(self.plan_path)
        previous = store.get(self.owner, version)
        assert previous is not None
        linked = replace(
            previous.request,
            tasks=tuple(
                replace(item, prerequisite_ids=(OTHER_ID,))
                if item.id == TASK_ID
                else item
                for item in previous.request.tasks
            ),
        )
        solved = solve_schedule(linked)
        baseline = store.create_draft(
            self.owner,
            linked,
            solved.sessions,
            titles=dict(previous.titles),
            input_revision=previous.input_revision,
        )
        plan = replan_request(
            self.owner,
            baseline.version_id,
            PreviewRequest.model_validate(PREVIEW),
            NOW,
            store,
        )
        self.assertEqual(
            [item.prerequisite_ids for item in plan.adapted.request.tasks], [(), ()]
        )
        response = self.client.post(
            f"/api/scheduling/versions/{baseline.version_id}/replan", json=PREVIEW
        )
        self.assertEqual(response.status_code, 200)

    def test_agent_replan_explains_the_same_request_as_the_api(self) -> None:
        """The agent's certificate comes from the request the replan solved."""
        self.confirm(task())
        version = str(self.preview()["version_id"])
        self.block_at(NOW, NOW + timedelta(hours=2))
        ctx = ToolContext(
            owner=self.owner,
            turn="t",
            now=NOW,
            plans=PlanStore(self.plan_path),
            memory=AgentStore(Path(self.folder.name) / "agent.sqlite3"),
            start_date=date(2026, 11, 25),
            timezone=ZONE,
        )
        replan(ctx, VersionArgs(version_id=version))
        assert ctx.plan is not None
        self.assertEqual(ctx.plan.result.status, SolveStatus.INFEASIBLE)
        self.assertIsNotNone(ctx.explanation)
        self.assertEqual(ctx.explanation, ctx.plan.explanation)

    def test_reapproving_an_earlier_version_rolls_back(self) -> None:
        """Approving an earlier, still-current version makes it the latest."""
        self.confirm(task(due="2026-11-26T23:00:00"))
        versions = "/api/scheduling/versions/"
        first = str(self.preview()["version_id"])
        self.client.post(versions + first + "/approve").raise_for_status()
        second = str(self.preview()["version_id"])
        self.client.post(versions + second + "/approve").raise_for_status()
        latest = "/api/scheduling/versions/latest-approved"
        self.assertEqual(self.client.get(latest).json()["plan"]["version_id"], second)
        self.assertEqual(
            self.client.get(versions + first + "/calendar.ics").status_code, 409
        )
        self.client.post(versions + first + "/approve").raise_for_status()
        self.assertEqual(self.client.get(latest).json()["plan"]["version_id"], first)
        self.assertEqual(
            self.client.get(versions + first + "/calendar.ics").status_code, 200
        )

    def test_unreadable_version_is_gone_rather_than_a_server_error(self) -> None:
        """A snapshot whose time zone is no longer supported answers HTTP 410."""
        self.confirm(task(due="2026-11-26T23:00:00"))
        version = str(self.preview()["version_id"])
        with closing(sqlite3.connect(self.plan_path)) as database, database:
            (raw,) = database.execute(
                "SELECT snapshot FROM plan_versions WHERE version_id = ?", (version,)
            ).fetchone()
            snapshot = json.loads(raw)
            snapshot["request"]["timezone"] = "Factory"
            database.execute(
                "UPDATE plan_versions SET snapshot = ? WHERE version_id = ?",
                (json.dumps(snapshot).encode(), version),
            )
        versions = "/api/scheduling/versions/"
        for response in (
            self.client.get(versions + version + "/calendar.ics"),
            self.client.post(versions + version + "/approve"),
            self.client.post(versions + version + "/replan", json=PREVIEW),
        ):
            with self.subTest(url=str(response.url)):
                self.assertEqual(response.status_code, 410)
                self.assertIn("can no longer be read", response.json()["detail"])

    def test_missing_version_mentions_draft_pruning(self) -> None:
        """A 404 tells the student old unapproved drafts are removed."""
        response = self.client.get(
            f"/api/scheduling/versions/{uuid4().hex}/calendar.ics"
        )
        self.assertEqual(response.status_code, 404)
        self.assertIn("newest", response.json()["detail"])

    def test_approving_the_latest_version_again_changes_nothing(self) -> None:
        """A repeated approval of the latest version keeps its sequence number."""
        self.confirm(task(due="2026-11-26T23:00:00"))
        version = str(self.preview()["version_id"])
        approve = f"/api/scheduling/versions/{version}/approve"
        first = self.client.post(approve).json()
        with closing(sqlite3.connect(self.plan_path)) as database:
            before = database.execute(
                "SELECT approval_seq FROM plan_versions"
            ).fetchall()
        self.assertEqual(self.client.post(approve).json(), first)
        with closing(sqlite3.connect(self.plan_path)) as database:
            after = database.execute(
                "SELECT approval_seq FROM plan_versions"
            ).fetchall()
        self.assertEqual(before, after)

    def test_clearing_constraints_drops_baseline_study_windows_on_replan(self) -> None:
        """Saved constraints replace the baseline's windows, like its limit."""
        self.confirm(task(due="2026-11-26T23:00:00"))
        self.client.put(
            CONSTRAINTS, json={"study_start": "13:00", "study_end": "15:00"}
        ).raise_for_status()
        version = str(self.preview()["version_id"])
        self.client.put(CONSTRAINTS, json={}).raise_for_status()
        body = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=PREVIEW
        ).json()
        stored = PlanStore(self.plan_path).get(self.owner, body["version_id"])
        assert stored is not None
        self.assertIsNone(stored.request.study_windows)


class StudyHoursModelTests(unittest.TestCase):
    """Check study-hour windows, fingerprints and the soft night objective."""

    def request(self) -> ScheduleRequest:
        """Build an empty request over two weeks starting on a DST change."""
        return ScheduleRequest(
            date(2026, 10, 31), ZONE, datetime(2026, 10, 31, 4, tzinfo=UTC), ()
        )

    def test_fingerprint_is_unchanged_without_study_hours(self) -> None:
        """Constraints saved before study hours keep their fingerprint."""
        plain = StudentConstraints(daily_max_minutes=120)
        # The exact data the fingerprint hashed before study hours existed.
        before = {"daily_max_minutes": 120, "blocked": []}
        self.assertEqual(
            plain.fingerprint(),
            sha256(json.dumps(before, sort_keys=True).encode()).hexdigest(),
        )
        hours = StudentConstraints(
            daily_max_minutes=120, study_start=time(8), study_end=time(22)
        )
        self.assertNotEqual(plain.fingerprint(), hours.fingerprint())
        self.assertFalse(
            StudentConstraints(study_start=time(8), study_end=time(9)).is_empty
        )

    def test_windows_follow_local_time_across_dst(self) -> None:
        """Each local day gets its window at the same wall-clock time."""
        constraints = StudentConstraints(study_start=time(9), study_end=time(17))
        windows = constraints.study_windows(date(2026, 10, 31), ZONE)
        assert windows is not None
        self.assertEqual(len(windows), 15)
        zone = ZoneInfo(ZONE)
        self.assertTrue(
            all(window.start.astimezone(zone).time() == time(9) for window in windows)
        )
        self.assertEqual(
            {window.end - window.start for window in windows}, {timedelta(hours=8)}
        )
        self.assertIsNone(StudentConstraints().study_windows(date(2026, 10, 31), ZONE))

    def test_overnight_hours_wrap_past_midnight(self) -> None:
        """An end before the start continues on the next local day."""
        constraints = StudentConstraints(study_start=time(22), study_end=time(2))
        windows = constraints.study_windows(date(2026, 11, 25), "UTC")
        assert windows is not None
        self.assertEqual(windows[0].start, datetime(2026, 11, 24, 22, tzinfo=UTC))
        self.assertEqual(windows[0].end, datetime(2026, 11, 25, 2, tzinfo=UTC))

    def test_apply_intersects_existing_windows(self) -> None:
        """Study hours narrow, never widen, windows already on the request."""
        base = replace(self.request(), timezone="UTC")
        start = datetime(2026, 10, 31, 6, tzinfo=UTC)
        narrowed = apply_constraints(
            replace(
                base, study_windows=(TimeInterval(start, start + timedelta(hours=6)),)
            ),
            StudentConstraints(study_start=time(10), study_end=time(20)),
        )
        self.assertEqual(
            narrowed.study_windows,
            (TimeInterval(start + timedelta(hours=4), start + timedelta(hours=6)),),
        )
        disjoint = apply_constraints(
            replace(
                base, study_windows=(TimeInterval(start, start + timedelta(hours=1)),)
            ),
            StudentConstraints(study_start=time(10), study_end=time(20)),
        )
        self.assertEqual(disjoint.study_windows, ())

    def test_logged_work_is_grouped_by_local_day_inside_the_window(self) -> None:
        """Entries count on their local logging day; others are ignored."""
        entries = [
            (datetime(2026, 11, 25, 3, tzinfo=UTC), 20),  # Nov 24 in New York
            (datetime(2026, 11, 25, 14, tzinfo=UTC), 30),
            (datetime(2026, 11, 25, 20, tzinfo=UTC), 15),
            (datetime(2026, 12, 20, 14, tzinfo=UTC), 45),
            (datetime(2026, 11, 26, 14, tzinfo=UTC), 0),
        ]
        self.assertEqual(
            logged_by_day(entries, start_date=date(2026, 11, 25), timezone=ZONE),
            (LoggedWork(date(2026, 11, 25), 45),),
        )
        for minutes in (-1, True, 1.5):
            with self.subTest(minutes=minutes), self.assertRaises(ValueError):
                LoggedWork(date(2026, 11, 25), cast("int", minutes))

    def test_rejects_malformed_study_hours(self) -> None:
        """The model enforces the same rules as the HTTP route."""
        with self.assertRaises(ValidationError):
            StudentConstraints(study_start=time(9, 0, 1), study_end=time(17))
        with self.assertRaises(ValidationError):
            StudentConstraints(study_start=time(9, tzinfo=UTC), study_end=time(17))

    def test_night_helper_uses_local_hours(self) -> None:
        """23:00-07:00 local is night; 07:00 local is not."""
        self.assertTrue(is_night(datetime(2026, 11, 25, 4, tzinfo=UTC), ZONE))
        self.assertFalse(is_night(datetime(2026, 11, 25, 12, tzinfo=UTC), ZONE))
        light = replace(
            self.request(),
            tasks=(Task("a", datetime(2026, 11, 3, 4, tzinfo=UTC), 300),),
        )
        result = solve_schedule(light)
        self.assertFalse([s for s in result.sessions if is_night(s.start, ZONE)])


if __name__ == "__main__":
    unittest.main()
