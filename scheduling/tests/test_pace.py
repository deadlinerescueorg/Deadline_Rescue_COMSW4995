"""Pace learning: estimator maths, the sample store and the HTTP contract.

The estimator is a shrunk average of actual-to-estimated ratios over finished
tasks. The store remembers the first estimate each task was seen with, so a
student who raised an estimate while working leaves a visible overrun even
though logged work is capped at the estimate.
"""

import os
import sqlite3
import tempfile
import unittest
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

from fastapi.testclient import TestClient
from httpx2 import Response

from intake.api import (
    Confirmed,
    Finished,
    PlanningInputs,
    StaleTask,
    Task,
    finish_task,
    planning_inputs,
    save_tasks,
)
from scheduling import pace_report
from scheduling.api import app
from scheduling.pace import (
    MAX_RATIO,
    MIN_FINISHED,
    MIN_RATIO,
    PaceSample,
    estimate_pace,
    ratio_for,
    real_minutes,
    scaled_total,
    timed_minutes,
)
from scheduling.pace_report import PaceReport
from scheduling.plan_store import PaceTask, PlanStore

ZONE = "America/New_York"
HEADERS = {"X-Requested-With": "deadline-rescue"}
IDS = [str(uuid5(NAMESPACE_URL, f"pace-task-{n}")) for n in range(8)]


def samples(course: str, *pairs: tuple[int, int]) -> list[PaceSample]:
    """Build samples of one course from (estimated, actual) pairs."""
    return [PaceSample(course, e, a) for e, a in pairs]


class EstimatorTests(unittest.TestCase):
    """The pure maths."""

    def test_too_few_finished_tasks_gives_nothing(self) -> None:
        """Below the minimum there is no pace, however extreme the ratios."""
        pace = estimate_pace(samples("A", *[(60, 120)] * (MIN_FINISHED - 1)))
        self.assertIsNone(pace.ratio)
        self.assertEqual(pace.finished, MIN_FINISHED - 1)
        self.assertIsNone(ratio_for(pace, "A"))

    def test_small_samples_are_shrunk_toward_one(self) -> None:
        """Three tasks at 1.5x are not believed in full."""
        pace = estimate_pace(samples("A", *[(60, 90)] * 3))
        assert pace.ratio is not None
        self.assertGreater(pace.ratio, 1.0)
        self.assertLess(pace.ratio, 1.5)

    def test_more_data_moves_closer_to_the_observation(self) -> None:
        """A longer history trusts itself more."""
        few = estimate_pace(samples("A", *[(60, 90)] * 3)).ratio
        many = estimate_pace(samples("A", *[(60, 90)] * 12)).ratio
        assert few is not None
        assert many is not None
        self.assertGreater(many, few)

    def test_clamped_to_the_sane_range(self) -> None:
        """Wild ratios stay within the clamp."""
        high = estimate_pace(samples("A", *[(10, 1000)] * 50)).ratio
        low = estimate_pace(samples("A", *[(1000, 1)] * 50)).ratio
        self.assertEqual(high, MAX_RATIO)
        self.assertEqual(low, MIN_RATIO)

    def test_course_pace_needs_its_own_samples(self) -> None:
        """A course with too little data falls back to the whole-student pace."""
        data = samples("A", *[(60, 90)] * 6) + samples("B", (60, 120))
        pace = estimate_pace(data)
        self.assertEqual(ratio_for(pace, "B"), (pace.ratio, "all"))
        self.assertEqual(ratio_for(pace, "Other"), (pace.ratio, "all"))

    def test_course_pace_differs_when_there_is_enough_data(self) -> None:
        """Enough tasks in a course give it its own ratio."""
        data = samples("A", *[(60, 90)] * 6) + samples("B", *[(60, 60)] * 6)
        pace = estimate_pace(data)
        a, basis_a = ratio_for(pace, "A") or (0.0, "")
        b, basis_b = ratio_for(pace, "B") or (0.0, "")
        self.assertEqual((basis_a, basis_b), ("course", "course"))
        self.assertGreater(a, b)

    def test_quicker_and_slower_work_move_the_ratio_both_ways(self) -> None:
        """Tasks done early pull the ratio below 1; overruns push it above."""
        quick = estimate_pace(samples("A", (60, 40), (60, 45), (90, 60)))
        slow = estimate_pace(samples("A", (60, 90), (60, 75), (90, 120)))
        assert quick.ratio is not None
        assert slow.ratio is not None
        self.assertLess(quick.ratio, 1.0)
        self.assertGreater(slow.ratio, 1.0)
        self.assertAlmostEqual(quick.ratio, (40 / 60 + 45 / 60 + 60 / 90 + 3) / 6)

    def test_scaled_total_keeps_logged_work_and_rounds(self) -> None:
        """Only the remaining time is scaled, in 5-minute steps."""
        self.assertEqual(scaled_total(completed=30, remaining=60, ratio=1.2), 100)
        self.assertEqual(scaled_total(completed=0, remaining=100, ratio=1.0), 100)
        self.assertEqual(scaled_total(completed=0, remaining=61, ratio=1.2), 75)

    def test_rounding_never_reverses_the_direction(self) -> None:
        """A small ratio on a tiny remainder cannot shrink the estimate."""
        self.assertEqual(scaled_total(completed=0, remaining=6, ratio=1.05), 6)
        self.assertEqual(scaled_total(completed=0, remaining=9, ratio=0.95), 9)

    def test_scaled_total_never_exceeds_the_api_limit(self) -> None:
        """The estimate field tops out at two weeks of minutes."""
        self.assertEqual(scaled_total(completed=0, remaining=20_000, ratio=2.0), 20_160)

    def test_real_minutes_replace_capped_timed_work_both_ways(self) -> None:
        """Timed sessions count at the timer's minutes, untimed ones as logged."""
        # 60 logged; one timed 30-minute session really took 55: an overrun.
        self.assertEqual(real_minutes(60, timed_logged=30, timed_actual=55), 85)
        # A timed 60-minute session done in 40: quicker than planned.
        self.assertEqual(real_minutes(60, timed_logged=60, timed_actual=40), 40)
        # Capped to nothing (the estimate was already met) yet 20 real minutes.
        self.assertEqual(real_minutes(60, timed_logged=0, timed_actual=20), 80)
        self.assertEqual(real_minutes(60, timed_logged=0, timed_actual=0), 60)

    def test_a_runaway_timer_counts_as_twice_the_session_at_most(self) -> None:
        """A timer left running all night cannot pin the pace on its own."""
        self.assertEqual(timed_minutes(1440, session_minutes=60), 120)
        self.assertEqual(timed_minutes(85, session_minutes=60), 85)
        self.assertEqual(timed_minutes(10, session_minutes=60), 10)
        self.assertEqual(timed_minutes(45, session_minutes=25), 45)
        self.assertEqual(timed_minutes(60, session_minutes=25), 50)

    def test_inconsistent_timer_data_falls_back_to_logged(self) -> None:
        """Timed shares above the logged total cannot be trusted."""
        self.assertEqual(real_minutes(30, timed_logged=60, timed_actual=90), 30)

    def test_degenerate_samples_are_ignored(self) -> None:
        """Zero estimates cannot make a ratio."""
        pace = estimate_pace([PaceSample("A", 0, 30)] * 5)
        self.assertEqual(pace.finished, 0)
        self.assertIsNone(pace.ratio)


class StoreTests(unittest.TestCase):
    """What the plan store keeps about finished tasks."""

    def setUp(self) -> None:
        """Open an empty store."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = PlanStore(Path(folder.name) / "plans.sqlite3")

    def test_first_estimate_is_kept(self) -> None:
        """A later estimate does not replace the baseline."""
        self.store.sync_pace("o", [PaceTask("t", "A", 60, 0)])
        self.store.sync_pace("o", [PaceTask("t", "A", 90, 90)])
        self.assertEqual(self.store.pace_samples("o"), [PaceSample("A", 60, 90)])

    def test_unfinished_and_unlogged_tasks_are_not_samples(self) -> None:
        """Only tasks whose logged minutes reached the estimate count."""
        self.store.sync_pace(
            "o",
            [
                PaceTask("a", "A", 60, 30),
                PaceTask("b", "A", 60, 0),
                PaceTask("c", "A", 60, 60),
            ],
        )
        self.assertEqual(self.store.pace_samples("o"), [PaceSample("A", 60, 60)])

    def test_finished_early_is_a_faster_sample(self) -> None:
        """A lowered estimate the logged work reached reads as quicker work."""
        self.store.sync_pace("o", [PaceTask("t", "A", 60, 40)])
        self.store.sync_pace("o", [PaceTask("t", "A", 40, 40)])
        self.assertEqual(self.store.pace_samples("o"), [PaceSample("A", 60, 40)])

    def test_adjusted_tasks_are_excluded(self) -> None:
        """A task whose estimate was set from the pace says nothing about it."""
        self.store.sync_pace("o", [PaceTask("t", "A", 60, 0)])
        self.store.mark_pace_adjusted("o", ["t"])
        self.store.sync_pace("o", [PaceTask("t", "A", 72, 72)])
        self.assertEqual(self.store.pace_samples("o"), [])

    def test_owners_are_separate_and_deletable(self) -> None:
        """One workspace never sees or keeps another's samples."""
        self.store.sync_pace("o", [PaceTask("t", "A", 60, 60)])
        self.store.sync_pace("p", [PaceTask("t", "A", 60, 60)])
        self.store.delete_owner("o")
        self.assertEqual(self.store.pace_samples("o"), [])
        self.assertEqual(len(self.store.pace_samples("p")), 1)


def task(task_id: str, minutes: int, course: str = "CHEM 101") -> dict[str, object]:
    """One intake confirmation payload."""
    return {
        "id": task_id,
        "title": f"Problem set {task_id[-2:]}",
        "course": course,
        "due": "2026-12-20T23:00:00",
        "minutes": minutes,
        "priority": "normal",
        "source": "a.pdf",
        "page": 1,
        "excerpt": "Do it.",
    }


class PaceApiTests(unittest.TestCase):
    """The HTTP contract of ``/api/scheduling/pace``."""

    def setUp(self) -> None:
        """Fresh databases and client."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(folder.name) / "w.sqlite3"),
            DEADLINE_PLAN_DB=str(Path(folder.name) / "p.sqlite3"),
        )
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def confirm(self, *tasks: dict[str, object]) -> None:
        """Save tasks through intake."""
        self.client.post(
            "/api/intake/confirm", json={"timezone": ZONE, "tasks": list(tasks)}
        ).raise_for_status()

    def finish(self, task_id: str, first: int, final: int) -> None:
        """See a task at ``first`` minutes, raise it to ``final``, log it all."""
        self.confirm(task(task_id, first))
        self.client.get("/api/intake/workspace")
        self.confirm(task(task_id, final))
        self.client.post(
            f"/api/intake/tasks/{task_id}/work",
            json={
                "entry_id": str(uuid5(NAMESPACE_URL, f"work-{task_id}")),
                "minutes": final,
            },
        ).raise_for_status()
        self.client.get("/api/intake/workspace")

    def pace(self) -> dict[str, Any]:
        """Read the pace report."""
        response = self.client.get("/api/scheduling/pace")
        response.raise_for_status()
        report: dict[str, Any] = response.json()
        return report

    def test_new_workspace_has_no_suggestion(self) -> None:
        """No finished tasks: calm and empty."""
        report = self.pace()
        self.assertFalse(report["ready"])
        self.assertEqual(report["suggestions"], [])
        self.assertIsNone(report["ratio"])

    def test_needs_enough_finished_tasks(self) -> None:
        """Two finished overruns are not enough."""
        self.finish(IDS[0], 60, 90)
        self.finish(IDS[1], 60, 90)
        self.confirm(task(IDS[5], 100))
        report = self.pace()
        self.assertFalse(report["ready"])
        self.assertEqual(report["finished_tasks"], 2)
        self.assertEqual(report["suggestions"], [])

    def test_suggests_more_time_for_remaining_tasks(self) -> None:
        """After enough overruns, unfinished tasks get a gentle suggestion."""
        for n in range(3):
            self.finish(IDS[n], 60, 90)
        self.confirm(task(IDS[5], 100))
        report = self.pace()
        self.assertTrue(report["ready"])
        (suggestion,) = report["suggestions"]
        self.assertEqual(suggestion["task_id"], IDS[5])
        self.assertEqual(suggestion["from_minutes"], 100)
        self.assertGreater(suggestion["to_minutes"], 100)
        self.assertIn("more time", suggestion["message"])
        for word in ("behind", "late", "slow", "fail", "!"):
            self.assertNotIn(word, suggestion["message"].lower())

    def test_estimates_are_never_changed_by_reading(self) -> None:
        """A GET only suggests."""
        for n in range(3):
            self.finish(IDS[n], 60, 90)
        self.confirm(task(IDS[5], 100))
        self.pace()
        tasks = self.client.get("/api/intake/workspace").json()["tasks"]
        self.assertEqual(
            next(t for t in tasks if t["id"] == IDS[5])["estimated_minutes"], 100
        )

    def test_deleted_and_detached_work_is_ignored(self) -> None:
        """A removed unfinished task and its tombstoned work add no sample."""
        for n in range(2):
            self.finish(IDS[n], 60, 90)
        self.confirm(task(IDS[2], 60))
        self.client.get("/api/intake/workspace")
        self.client.post(
            f"/api/intake/tasks/{IDS[2]}/work",
            json={"entry_id": "00000000-0000-4000-8000-000000000099", "minutes": 20},
        ).raise_for_status()
        self.client.delete(f"/api/intake/tasks/{IDS[2]}").raise_for_status()
        self.assertEqual(self.pace()["finished_tasks"], 2)

    def test_finished_tasks_cleared_still_count(self) -> None:
        """Clearing finished tasks keeps what was learned from them."""
        for n in range(3):
            self.finish(IDS[n], 60, 90)
        self.client.post("/api/intake/tasks/clear-finished", headers=HEADERS)
        self.assertEqual(self.pace()["finished_tasks"], 3)

    def test_apply_updates_estimates_once(self) -> None:
        """Accepting changes the estimate through intake, and only once."""
        for n in range(3):
            self.finish(IDS[n], 60, 90)
        self.confirm(task(IDS[5], 100))
        (suggestion,) = self.pace()["suggestions"]
        body = self._accept(suggestion)
        first = self.client.post(
            "/api/scheduling/pace/apply", json=body, headers=HEADERS
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["applied"], [IDS[5]])
        tasks = self.client.get("/api/intake/workspace").json()["tasks"]
        self.assertEqual(
            next(t for t in tasks if t["id"] == IDS[5])["estimated_minutes"],
            suggestion["to_minutes"],
        )
        # A repeat of the same accept is stale: the task has moved on.
        again = self.client.post(
            "/api/scheduling/pace/apply", json=body, headers=HEADERS
        )
        self.assertEqual(again.status_code, 409)
        self.assertEqual(self.pace()["suggestions"], [])

    def test_apply_rejects_a_changed_estimate(self) -> None:
        """If the estimate moved since the student saw it, nothing changes."""
        suggestion = self._offer()
        self.confirm(task(IDS[5], 120))
        result = self.client.post(
            "/api/scheduling/pace/apply",
            json=self._accept(suggestion),
            headers=HEADERS,
        )
        self.assertEqual(result.status_code, 409)
        tasks = self.client.get("/api/intake/workspace").json()["tasks"]
        self.assertEqual(
            next(t for t in tasks if t["id"] == IDS[5])["estimated_minutes"], 120
        )

    def test_apply_rejects_when_the_offer_moved(self) -> None:
        """A target the student did not see is never applied."""
        suggestion = self._offer()
        body = self._accept(suggestion)
        body["tasks"][0]["to_minutes"] += 5
        result = self.client.post(
            "/api/scheduling/pace/apply", json=body, headers=HEADERS
        )
        self.assertEqual(result.status_code, 409)

    def test_apply_rejects_a_deleted_task(self) -> None:
        """A task cleared since the student looked is refused, not a 500."""
        suggestion = self._offer()
        self.client.delete(f"/api/intake/tasks/{IDS[5]}").raise_for_status()
        result = self.client.post(
            "/api/scheduling/pace/apply",
            json=self._accept(suggestion),
            headers=HEADERS,
        )
        self.assertEqual(result.status_code, 409)

    def _offer(self) -> dict[str, Any]:
        """Return the one suggestion shown for a 100-minute task."""
        for n in range(3):
            self.finish(IDS[n], 60, 90)
        self.confirm(task(IDS[5], 100))
        (suggestion,) = self.pace()["suggestions"]
        offer: dict[str, Any] = suggestion
        return offer

    @staticmethod
    def _accept(suggestion: dict[str, Any]) -> dict[str, Any]:
        """The apply body for a suggestion exactly as it was shown."""
        return {
            "tasks": [
                {
                    "task_id": suggestion["task_id"],
                    "from_minutes": suggestion["from_minutes"],
                    "to_minutes": suggestion["to_minutes"],
                    "revision": suggestion["revision"],
                }
            ]
        }

    def _due(self) -> str:
        """The stored deadline of the pace task."""
        tasks = self.client.get("/api/intake/workspace").json()["tasks"]
        return str(next(t for t in tasks if t["id"] == IDS[5])["due"])

    def test_apply_keeps_the_document_link(self) -> None:
        """Applying a suggestion re-saves the task without clearing its document."""
        document = "ab" * 32
        for n in range(3):
            self.finish(IDS[n], 60, 90)
        self.confirm(task(IDS[5], 100) | {"document": document})
        (suggestion,) = self.pace()["suggestions"]
        result = self.client.post(
            "/api/scheduling/pace/apply",
            json=self._accept(suggestion),
            headers=HEADERS,
        )
        self.assertEqual(result.status_code, 200, result.text)
        with closing(sqlite3.connect(os.environ["DEADLINE_DB"])) as db:
            (stored,) = db.execute(
                "SELECT document FROM intake_tasks WHERE id=?", (IDS[5],)
            ).fetchone()
        self.assertEqual(stored, document)

    def test_apply_rejects_a_task_edited_after_the_suggestion(self) -> None:
        """A deadline change in another tab makes the suggestion stale (409)."""
        offer = self._offer()
        edited = task(IDS[5], 100) | {"due": "2026-12-22T23:00:00"}
        self.confirm(edited)
        result = self.client.post(
            "/api/scheduling/pace/apply", json=self._accept(offer), headers=HEADERS
        )
        self.assertEqual(result.status_code, 409, result.text)
        self.assertIn("changed since you looked", result.json()["detail"])
        self.assertEqual(self._due(), "2026-12-23T04:00:00+00:00")
        # Re-offered against the new revision, and that one can be accepted.
        fresh = self.pace()["suggestions"][0]
        self.assertGreater(fresh["revision"], offer["revision"])
        again = self.client.post(
            "/api/scheduling/pace/apply", json=self._accept(fresh), headers=HEADERS
        )
        self.assertEqual(again.json()["applied"], [IDS[5]])

    def test_apply_rejects_an_edit_landing_while_it_applies(self) -> None:
        """An edit between reading the task and writing it is not overwritten."""
        offer = self._offer()
        self._edit_after_check(IDS[5])
        result = self.client.post(
            "/api/scheduling/pace/apply", json=self._accept(offer), headers=HEADERS
        )
        self.assertEqual(result.status_code, 409, result.text)
        self.assertEqual(self._due(), "2026-12-23T04:00:00+00:00")

    def test_apply_is_all_or_nothing_when_a_later_item_goes_stale(self) -> None:
        """An edit landing on the second task leaves the first one unchanged."""
        for n in range(3):
            self.finish(IDS[n], 60, 90)
        self.confirm(task(IDS[5], 100))
        self.confirm(task(IDS[6], 100))
        offers = self.pace()["suggestions"]
        self.assertEqual(len(offers), 2)
        body = {"tasks": [self._accept(o)["tasks"][0] for o in offers]}
        self._edit_after_check(body["tasks"][-1]["task_id"])
        result = self.client.post(
            "/api/scheduling/pace/apply", json=body, headers=HEADERS
        )
        self.assertEqual(result.status_code, 409, result.text)
        estimates = {
            t["id"]: t["estimated_minutes"]
            for t in self.client.get("/api/intake/workspace").json()["tasks"]
        }
        self.assertEqual(estimates[IDS[5]], 100)
        self.assertEqual(estimates[IDS[6]], 100)

    def _edit_after_check(self, task_id: str) -> None:
        """Make another tab edit ``task_id`` right after apply's staleness check.

        Deterministic: the report build arms a one-shot hook, and the next read
        of the saved tasks (apply's own) returns its snapshot and then edits.
        """
        armed = [False]
        real_report, real_inputs = pace_report.build_report, planning_inputs

        def report(owner: str, store: PlanStore) -> PaceReport:
            """Arm the hook once the suggestions have been read."""
            result = real_report(owner, store)
            armed[0] = True
            return result

        def inputs(owner: str) -> PlanningInputs:
            """Return the snapshot, then land the edit behind it."""
            snapshot = real_inputs(owner)
            if armed[0]:
                armed[0] = False
                self.confirm(task(task_id, 100) | {"due": "2026-12-22T23:00:00"})
            return snapshot

        for name, fake in (("build_report", report), ("planning_inputs", inputs)):
            patcher = patch.object(pace_report, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_apply_needs_the_csrf_header(self) -> None:
        """A bare cross-site style write is refused."""
        body = {
            "tasks": [
                {
                    "task_id": IDS[5],
                    "from_minutes": 100,
                    "to_minutes": 130,
                    "revision": 1,
                }
            ]
        }
        self.assertEqual(
            self.client.post("/api/scheduling/pace/apply", json=body).status_code, 403
        )

    def store(self) -> PlanStore:
        """Open this test's plan store directly."""
        return PlanStore(Path(os.environ["DEADLINE_PLAN_DB"]))

    def owner(self) -> str:
        """Return this client's workspace id, from its cookie."""
        self.client.get("/api/intake/workspace")
        return str(self.client.cookies.get("dr_workspace"))

    def test_first_estimate_is_remembered_when_saved(self) -> None:
        """An edit made before any read does not become the first estimate."""
        self.confirm(task(IDS[0], 60))
        self.confirm(task(IDS[0], 90))
        self.client.post(
            f"/api/intake/tasks/{IDS[0]}/work",
            json={"entry_id": str(uuid5(NAMESPACE_URL, "w0")), "minutes": 90},
        ).raise_for_status()
        self.pace()
        self.assertEqual(
            self.store().pace_samples(self.owner()), [PaceSample("CHEM 101", 60, 90)]
        )

    def test_apply_flags_the_task_before_its_estimate_changes(self) -> None:
        """A crash after the new estimate is saved can never leave it unflagged."""
        offer = self._offer()
        store, seen = self.store(), []
        real = save_tasks

        def save(owner: str, items: Sequence[tuple[Task, str]]) -> Confirmed:
            """Record the flags as the estimate is written."""
            seen.append(store.pace_adjusted(owner))
            return real(owner, items)

        with patch.object(pace_report, "save_tasks", save):
            result = self.client.post(
                "/api/scheduling/pace/apply", json=self._accept(offer), headers=HEADERS
            )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(seen, [{IDS[5]}])

    def test_failed_apply_leaves_the_task_unflagged(self) -> None:
        """When the write fails, the task is offered again as before."""
        offer = self._offer()

        def fail(_owner: str, _items: Sequence[tuple[Task, str]]) -> Confirmed:
            """Stand in for a database error inside the intake write."""
            raise sqlite3.OperationalError("disk I/O error")

        with (
            patch.object(pace_report, "save_tasks", fail),
            self.assertRaises(sqlite3.OperationalError),
        ):
            self.client.post(
                "/api/scheduling/pace/apply", json=self._accept(offer), headers=HEADERS
            )
        self.assertEqual(self.store().pace_adjusted(self.owner()), set())
        self.assertEqual(self.pace()["suggestions"], [offer])

    def test_a_losing_apply_keeps_the_winners_flag(self) -> None:
        """Another request saved the same suggestion first: its flag stays."""
        offer = self._offer()

        def lose(owner: str, items: Sequence[tuple[Task, str]]) -> Confirmed:
            """Let a concurrent apply commit first, then refuse this one."""
            save_tasks(owner, items)
            raise StaleTask

        with patch.object(pace_report, "save_tasks", lose):
            result = self.client.post(
                "/api/scheduling/pace/apply", json=self._accept(offer), headers=HEADERS
            )
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.store().pace_adjusted(self.owner()), {IDS[5]})
        self.assertEqual(self.pace()["suggestions"], [])

    def test_saving_never_waits_on_pace_learning(self) -> None:
        """A plan-store failure cannot fail a save or a Done early."""
        with patch.object(
            PlanStore, "sync_pace", side_effect=sqlite3.OperationalError("locked")
        ):
            self.confirm(task(IDS[0], 60))
            self.client.post(
                f"/api/intake/tasks/{IDS[0]}/work",
                json={"entry_id": str(uuid5(NAMESPACE_URL, "w")), "minutes": 30},
            ).raise_for_status()
            done = self.client.post(
                f"/api/intake/tasks/{IDS[0]}/finish", json={"revision": 1}
            )
        self.assertEqual(done.status_code, 200, done.text)
        (saved,) = self.client.get("/api/intake/workspace").json()["tasks"]
        self.assertEqual(saved["estimated_minutes"], 30)

    def revision(self, task_id: str) -> int:
        """Return the saved task's current revision."""
        tasks = self.client.get("/api/intake/workspace").json()["tasks"]
        return int(next(t for t in tasks if t["id"] == task_id)["revision"])

    def done_early(self, task_id: str, first: int, logged: int) -> Response:
        """Save a task at ``first`` minutes, log ``logged`` and mark it done."""
        self.confirm(task(task_id, first))
        self.client.post(
            f"/api/intake/tasks/{task_id}/work",
            json={"entry_id": str(uuid5(NAMESPACE_URL, task_id)), "minutes": logged},
        ).raise_for_status()
        return self.client.post(
            f"/api/intake/tasks/{task_id}/finish",
            json={"revision": self.revision(task_id)},
        )

    def test_done_early_lowers_the_estimate_to_the_logged_work(self) -> None:
        """The task is finished at the minutes it really took."""
        self.confirm(task(IDS[0], 60))
        self.confirm(task(IDS[1], 30))  # Takes the next workspace revision.
        self.client.post(
            f"/api/intake/tasks/{IDS[0]}/work",
            json={"entry_id": str(uuid5(NAMESPACE_URL, "w")), "minutes": 40},
        ).raise_for_status()
        result = self.client.post(
            f"/api/intake/tasks/{IDS[0]}/finish", json={"revision": 1}
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(
            result.json(), {"estimated_minutes": 40, "completed_minutes": 40}
        )
        tasks = self.client.get("/api/intake/workspace").json()["tasks"]
        saved = next(t for t in tasks if t["id"] == IDS[0])
        self.assertEqual((saved["estimated_minutes"], saved["minutes"]), (40, 0))
        # A fresh revision from the workspace counter (1 and 2 went to the
        # two saves), never one another task already had.
        self.assertEqual(saved["revision"], 3)

    def test_tasks_done_early_teach_a_quicker_pace(self) -> None:
        """Three early finishes suggest less time, even once cleared."""
        for n in range(3):
            self.done_early(IDS[n], 60, 40).raise_for_status()
        self.client.post("/api/intake/tasks/clear-finished", headers=HEADERS)
        self.confirm(task(IDS[5], 100))
        report = self.pace()
        self.assertEqual(report["finished_tasks"], 3)
        self.assertLess(report["ratio"], 1.0)
        (suggestion,) = report["suggestions"]
        self.assertLess(suggestion["to_minutes"], 100)
        self.assertIn("less time", suggestion["message"])

    def test_done_early_is_refused_calmly(self) -> None:
        """No logged work, an old revision or an unknown task change nothing."""
        self.confirm(task(IDS[0], 60))
        url = f"/api/intake/tasks/{IDS[0]}/finish"
        seen = self.revision(IDS[0])
        empty = self.client.post(url, json={"revision": seen})
        self.assertEqual(empty.status_code, 422)
        self.assertIn("Log the time you spent first", empty.json()["detail"])
        self.client.post(
            f"/api/intake/tasks/{IDS[0]}/work",
            json={"entry_id": str(uuid5(NAMESPACE_URL, "w")), "minutes": 20},
        ).raise_for_status()
        self.confirm(task(IDS[0], 70))  # Another tab edits it: a new revision.
        self.assertEqual(
            self.client.post(url, json={"revision": seen}).status_code, 409
        )
        missing = f"/api/intake/tasks/{IDS[7]}/finish"
        self.assertEqual(self.client.post(missing, json={}).status_code, 404)
        (saved,) = self.client.get("/api/intake/workspace").json()["tasks"]
        self.assertEqual(saved["estimated_minutes"], 70)

    def test_done_early_retry_is_not_refused(self) -> None:
        """Repeating a request that succeeded answers the same, unchanged."""
        seen = 0

        def remember(owner: str, task_id: str, revision: int | None) -> Finished:
            """Note the revision the first request carried."""
            nonlocal seen
            seen = revision or 0
            return finish_task(owner, task_id, revision)

        with patch("scheduling.api.finish_task", remember):
            first = self.done_early(IDS[0], 60, 40)
        again = self.client.post(
            f"/api/intake/tasks/{IDS[0]}/finish", json={"revision": seen}
        )
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json(), first.json())

    def test_workspace_delete_forgets_pace(self) -> None:
        """Deleting all data removes the learned samples."""
        for n in range(3):
            self.finish(IDS[n], 60, 90)
        self.assertEqual(self.pace()["finished_tasks"], 3)
        self.client.delete("/api/intake/workspace").raise_for_status()
        self.assertEqual(self.pace()["finished_tasks"], 0)
