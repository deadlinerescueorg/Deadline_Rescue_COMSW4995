"""Staged subtasks end to end: intake links -> adapter -> solver -> validator.

Covers how saved prerequisite links reach the solver (including work due
after the window, which moves one stage at a time), that plans keep stage
order, that the validator rejects a plan that breaks it, how explanations
describe the order, and that links are part of the planning fingerprint.
"""

import os
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from fastapi.testclient import TestClient

from intake.api import PlanningInputs
from intake.tests.inline_sandbox import use_inline_sandbox
from scheduling.api import _input_revision, app, planning_time
from scheduling.explain import explain_order
from scheduling.intake_adapter import linked_tasks
from scheduling.models import ScheduleRequest, Session, Task
from scheduling.solver import SolveStatus, solve_schedule
from scheduling.validation import ViolationCode, validate_schedule

ZONE = "America/New_York"
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
START = date(2026, 11, 25)
PREVIEW = {"start_date": "2026-11-25", "timezone": ZONE}
PAPER_ID = "5b0e1f8e-7f1e-4d0c-9d64-0a4c4f0c1a01"
WINDOW_END = datetime(2026, 12, 9, 5, tzinfo=UTC)


def at(day: int, hour: int = 17) -> datetime:
    """Return an instant on a November/December 2026 day (day > 30 is Dec)."""
    return datetime(2026, 11, 1, hour, tzinfo=UTC) + timedelta(days=day - 1)


class LinkedTasksTests(unittest.TestCase):
    """The adapter's rules for links (``linked_tasks``)."""

    def test_in_window_chains_keep_their_links(self) -> None:
        """Work due inside the window keeps every link for the solver."""
        tasks = [Task("topic", at(30), 60), Task("draft", at(30), 120)]
        planned, waiting = linked_tasks(tasks, {"draft": ["topic"]}, WINDOW_END)
        self.assertEqual(planned[1].prerequisite_ids, ("topic",))
        self.assertEqual(waiting, ())

    def test_links_to_tasks_out_of_scope_are_dropped(self) -> None:
        """A prerequisite due before the window is not in the request."""
        planned, _ = linked_tasks(
            [Task("draft", at(30), 60)], {"draft": ["overdue"]}, WINDOW_END
        )
        self.assertEqual(planned[0].prerequisite_ids, ())

    def test_later_chains_move_one_stage_at_a_time(self) -> None:
        """The first open stage gets a head start; later ones wait their turn."""
        tasks = [
            Task("topic", at(40), 60),
            Task("draft", at(40), 120),
            Task("paper", at(40), 30),
        ]
        links = {"draft": ["topic"], "paper": ["draft"]}
        planned, waiting = linked_tasks(tasks, links, WINDOW_END)
        self.assertEqual([t.id for t in planned], ["topic"])
        self.assertEqual(planned[0].prerequisite_ids, ())
        self.assertEqual(waiting, (("draft", "topic"), ("paper", "draft")))
        request = ScheduleRequest(START, ZONE, NOW, planned)
        self.assertIn("topic", request.head_start_targets())
        # Once the topic is chosen, the draft gets the head start.
        done = [replace(tasks[0], remaining_minutes=0), *tasks[1:]]
        planned, waiting = linked_tasks(done, links, WINDOW_END)
        self.assertEqual([t.id for t in planned], ["topic", "draft"])
        self.assertEqual(planned[1].prerequisite_ids, ())
        self.assertEqual(waiting, (("paper", "draft"),))

    def test_later_steps_before_work_due_now_must_finish_in_the_window(
        self,
    ) -> None:
        """A later-due prerequisite of in-window work stays linked and required."""
        tasks = [Task("read", at(40), 60), Task("quiz", at(30), 30)]
        planned, waiting = linked_tasks(tasks, {"quiz": ["read"]}, WINDOW_END)
        self.assertEqual(planned[1].prerequisite_ids, ("read",))
        self.assertEqual(waiting, ())
        request = ScheduleRequest(START, ZONE, NOW, planned)
        self.assertEqual(request.head_start_targets(), {})

    def test_later_work_waits_for_an_unfinished_in_window_stage(self) -> None:
        """A draft due later waits for an outline due this week."""
        tasks = [Task("outline", at(28), 60), Task("draft", at(40), 120)]
        planned, waiting = linked_tasks(tasks, {"draft": ["outline"]}, WINDOW_END)
        self.assertEqual([t.id for t in planned], ["outline"])
        self.assertEqual(waiting, (("draft", "outline"),))

    def test_finished_tasks_hold_no_links(self) -> None:
        """A finished assignment does not pin its open stage into the window.

        The finished task drops out of the links, so the open stage before
        it gets a head start instead of having to fit entirely now.
        """
        tasks = [Task("stage", at(90), 3000), Task("paper", at(90), 0)]
        planned, waiting = linked_tasks(tasks, {"paper": ["stage"]}, WINDOW_END)
        self.assertEqual([t.prerequisite_ids for t in planned], [(), ()])
        self.assertEqual(waiting, ())
        request = ScheduleRequest(START, ZONE, NOW, planned, daily_max_minutes=180)
        self.assertIn("stage", request.head_start_targets())
        result = solve_schedule(request)
        self.assertIn(result.status, (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL))

    def test_links_pass_through_finished_steps(self) -> None:
        """R -> F (finished) -> L behaves like R -> L, as after clearing F."""
        tasks = [
            Task("r", at(28), 120),
            Task("f", at(40), 0),
            Task("l", at(90), 600),
        ]
        links = {"f": ["r"], "l": ["f"]}
        planned, waiting = linked_tasks(tasks, links, WINDOW_END)
        self.assertEqual([t.id for t in planned], ["r", "f"])
        self.assertEqual(planned[1].prerequisite_ids, ())
        self.assertEqual(waiting, (("l", "r"),))


class StagedPlanTests(unittest.TestCase):
    """Plans keep stage order and the validator enforces it."""

    def setUp(self) -> None:
        """Four stages and their assignment, all due on Friday."""
        due = at(27, 22)
        self.tasks = (
            Task("topic", due, 30),
            Task("outline", due, 60, prerequisite_ids=("topic",)),
            Task("draft", due, 120, prerequisite_ids=("outline",)),
            Task("revise", due, 60, prerequisite_ids=("draft",)),
            Task("paper", due, 30, prerequisite_ids=("revise",)),
        )
        self.request = ScheduleRequest(START, ZONE, NOW, self.tasks)

    def test_plan_finishes_each_stage_before_the_next_starts(self) -> None:
        """Every block of a stage ends before the next stage's first block."""
        result = solve_schedule(self.request)
        self.assertIn(result.status, (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL))
        spans = {
            task.id: [s for s in result.sessions if s.task_id == task.id]
            for task in self.tasks
        }
        order = ["topic", "outline", "draft", "revise", "paper"]
        for earlier, later in pairwise(order):
            self.assertLessEqual(
                max(s.end for s in spans[earlier]),
                min(s.start for s in spans[later]),
            )

    def test_validator_rejects_a_plan_that_breaks_stage_order(self) -> None:
        """Swapping the outline and draft blocks is a prerequisite violation."""
        sessions = solve_schedule(self.request).sessions
        swap = {"outline": "draft", "draft": "outline"}
        outline = [s for s in sessions if s.task_id == "outline"]
        draft = [s for s in sessions if s.task_id == "draft"]
        # Give the first two draft slots to the outline and vice versa.
        broken = [s for s in sessions if s.task_id not in swap]
        broken += [replace(s, task_id="draft") for s in outline]
        broken += [replace(s, task_id="outline") for s in draft[:2]]
        broken += draft[2:]
        codes = {(v.code, v.task_id) for v in validate_schedule(self.request, broken)}
        self.assertIn((ViolationCode.PREREQUISITE, "draft"), codes)

    def test_explanation_lists_the_stage_order(self) -> None:
        """A simple chain reads as one line in planned order."""
        sessions = solve_schedule(self.request).sessions
        titles = {
            "topic": "Pick topic",
            "outline": "Outline",
            "draft": "Draft",
            "revise": "Revise",
            "paper": "Research paper",
        }
        self.assertEqual(
            explain_order(self.request, sessions, titles),
            [
                "In order: Pick topic, then Outline, then Draft, then Revise, then "
                "Research paper. Each starts once the one before is planned to "
                "finish."
            ],
        )

    def test_explanation_names_every_prerequisite_of_a_join(self) -> None:
        """A task after two others gets its own line."""
        due = at(27, 22)
        request = ScheduleRequest(
            START,
            ZONE,
            NOW,
            (
                Task("a", due, 30),
                Task("b", due, 30),
                Task("c", due, 30, prerequisite_ids=("a", "b")),
            ),
        )
        sessions = solve_schedule(request).sessions
        self.assertEqual(
            explain_order(request, sessions, {"a": "A", "b": "B", "c": "C"}),
            ["C starts once A and B are planned to finish."],
        )

    def test_no_order_line_without_planned_links(self) -> None:
        """Unlinked work and unplanned prerequisites say nothing."""
        lone = [Session("topic", NOW, NOW + timedelta(minutes=30))]
        self.assertEqual(explain_order(self.request, lone, {}), [])


class StagedWorkspaceApiTests(unittest.TestCase):
    """The combined app plans a workspace's stages in order."""

    def setUp(self) -> None:
        """Use a fixed clock and fresh databases."""
        use_inline_sandbox(self)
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

    def paper(self, due: str, minutes: int = 300) -> None:
        """Save the research paper."""
        self.client.post(
            "/api/intake/confirm",
            json={
                "timezone": ZONE,
                "tasks": [
                    {
                        "id": PAPER_ID,
                        "title": "Research paper",
                        "course": "ENGL 1010",
                        "due": due,
                        "minutes": minutes,
                        "priority": "normal",
                        "source": "syllabus.pdf",
                        "page": 1,
                        "excerpt": "",
                    }
                ],
            },
        ).raise_for_status()

    def stage(self, title: str, minutes: int) -> str:
        """Add a stage to the paper and return its id."""
        response = self.client.post(
            f"/api/intake/tasks/{PAPER_ID}/stages",
            json={"title": title, "minutes": minutes},
        )
        response.raise_for_status()
        stage_id: str = response.json()["id"]
        return stage_id

    def preview(self) -> dict[str, Any]:
        """Make a plan."""
        response = self.client.post("/api/scheduling/preview", json=PREVIEW)
        response.raise_for_status()
        body: dict[str, Any] = response.json()
        return body

    def test_stages_due_this_week_are_planned_in_order(self) -> None:
        """Each stage's blocks come after the stage before it."""
        self.paper("2026-11-27T17:00:00")
        ids = [self.stage("Outline", 60), self.stage("Draft", 120)]
        preview = self.preview()
        self.assertEqual(preview["result"]["status"], "feasible")
        sessions = preview["result"]["sessions"]
        order = [*ids, PAPER_ID]
        first = {
            t: min(s["start"] for s in sessions if s["task_id"] == t) for t in order
        }
        last = {t: max(s["end"] for s in sessions if s["task_id"] == t) for t in order}
        for earlier, later in pairwise(order):
            self.assertLessEqual(last[earlier], first[later])
        self.assertIn(
            "In order: Outline, then Draft, then Research paper.",
            preview["explanation"],
        )

    def test_later_stages_wait_and_the_explanation_says_so(self) -> None:
        """A paper due in four weeks gets a head start on its first stage."""
        self.paper("2026-12-23T17:00:00")
        topic = self.stage("Pick topic", 60)
        self.stage("Draft", 120)
        preview = self.preview()
        self.assertEqual({s["task_id"] for s in preview["result"]["sessions"]}, {topic})
        self.assertIn("A head start on Pick topic", preview["explanation"])
        self.assertIn(
            "Up next, once the steps before them are done: Draft and Research paper.",
            preview["explanation"],
        )

    def test_changing_links_stales_an_earlier_draft(self) -> None:
        """Links are planning inputs, so a draft made before an edit is stale."""
        self.paper("2026-11-27T17:00:00")
        outline, draft = self.stage("Outline", 60), self.stage("Draft", 60)
        version = self.preview()["version_id"]
        self.client.put(
            f"/api/intake/tasks/{PAPER_ID}/stages", json={"order": [draft, outline]}
        ).raise_for_status()
        response = self.client.post(f"/api/scheduling/versions/{version}/approve")
        self.assertEqual(response.status_code, 409)

    def test_replan_uses_the_current_links(self) -> None:
        """A replan follows the stage order saved now, not the baseline's."""
        self.paper("2026-11-27T17:00:00")
        outline, draft = self.stage("Outline", 60), self.stage("Draft", 60)
        version = self.preview()["version_id"]
        self.client.put(
            f"/api/intake/tasks/{PAPER_ID}/stages", json={"order": [draft, outline]}
        ).raise_for_status()
        response = self.client.post(
            f"/api/scheduling/versions/{version}/replan", json=PREVIEW
        )
        self.assertEqual(response.status_code, 200)
        sessions = response.json()["result"]["sessions"]
        last_draft = max(s["end"] for s in sessions if s["task_id"] == draft)
        first_outline = min(s["start"] for s in sessions if s["task_id"] == outline)
        self.assertLessEqual(last_draft, first_outline)

    def test_workspaces_without_links_keep_their_fingerprint(self) -> None:
        """Existing plans stay current: no links add nothing to the fingerprint."""

        def inputs(*tasks: dict[str, object]) -> PlanningInputs:
            return cast(
                "PlanningInputs",
                {"tasks": list(tasks), "busy": [], "calendars": [], "plans": []},
            )

        task: dict[str, object] = {
            "id": "t",
            "due": "2026-11-27T17:00:00+00:00",
            "minutes": 30,
            "priority": "normal",
            "title": "T",
            "course": "C",
        }
        bare = inputs(task)
        unlinked = inputs({**task, "prerequisites": []})
        linked = inputs({**task, "prerequisites": ["x"]})
        self.assertEqual(_input_revision(bare), _input_revision(unlinked))
        self.assertNotEqual(_input_revision(bare), _input_revision(linked))
