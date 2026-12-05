"""Prerequisite links and staged subtasks: PATCH, stage routes and cleanup.

Uses the throwaway database and frozen clock of ``test_storage.StorageCase``.
"""

import sqlite3
from contextlib import closing
from itertools import pairwise
from typing import Any

from fastapi.testclient import TestClient
from httpx2 import Response

from intake import api
from intake.stages import MAX_STAGES, StageRow, stage_positions, without
from intake.tests.test_storage import BASE, FUTURE, StorageCase, task


class LinkCase(StorageCase):
    """Helpers to read the workspace and drive the link routes."""

    def tasks(self) -> dict[str, dict[str, Any]]:
        """Return saved tasks by id."""
        saved = self.client.get(BASE + "/workspace").json()["tasks"]
        return {item["id"]: item for item in saved}

    def link(
        self, item: dict[str, Any], *before: dict[str, Any], **extra: object
    ) -> Response:
        """PATCH ``item`` to come after ``before``."""
        return self.client.patch(
            f"{BASE}/tasks/{item['id']}",
            json={"prerequisites": [b["id"] for b in before], **extra},
        )

    def add_stage(
        self, parent: dict[str, Any], title: str, **extra: object
    ) -> Response:
        """Add a stage to ``parent``."""
        body = {"title": title, "minutes": extra.pop("minutes", 60), **extra}
        return self.client.post(f"{BASE}/tasks/{parent['id']}/stages", json=body)


class PrerequisitePatchTests(LinkCase):
    """``PATCH /tasks/{id}`` sets and clears prerequisites safely."""

    def test_sets_and_clears_prerequisites_and_bumps_the_revision(self) -> None:
        """Links show in the workspace; an empty list clears them."""
        first, second = task(title="Read"), task(title="Write")
        self.confirm(first, second)
        before = self.tasks()[second["id"]]["revision"]
        res = self.link(second, first)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["prerequisites"], [first["id"]])
        saved = self.tasks()
        self.assertEqual(saved[second["id"]]["prerequisites"], [first["id"]])
        self.assertGreater(saved[second["id"]]["revision"], before)
        self.assertEqual(saved[first["id"]]["prerequisites"], [])
        self.assertEqual(self.link(second).status_code, 200)
        self.assertEqual(self.tasks()[second["id"]]["prerequisites"], [])

    def test_rejects_cycles_and_self_links_without_changing_anything(self) -> None:
        """A loop, direct or through a chain, is a calm 422."""
        a, b, c = task(title="A"), task(title="B"), task(title="C")
        self.confirm(a, b, c)
        unchanged = self.tasks()[a["id"]]["revision"]
        self.assertEqual(self.link(b, a).status_code, 200)
        self.assertEqual(self.link(c, b).status_code, 200)
        for item, before in ((a, c), (a, b), (a, a)):
            with self.subTest(item=item["title"], before=before["title"]):
                res = self.link(item, before)
                self.assertEqual(res.status_code, 422)
                self.assertIn("loop back", res.json()["detail"])
        saved = self.tasks()
        self.assertEqual(saved[a["id"]]["prerequisites"], [])
        self.assertEqual(saved[a["id"]]["revision"], unchanged)

    def test_prerequisites_must_belong_to_this_workspace(self) -> None:
        """Another workspace's task looks exactly like an unknown one."""
        mine, theirs = task(), task()
        self.confirm(mine)
        self.confirm(theirs, client=TestClient(api.app))
        for other in (theirs, task()):
            res = self.link(mine, other)
            self.assertEqual(res.status_code, 422)
            self.assertIn("isn't one of your saved", res.json()["detail"])
        self.assertEqual(self.tasks()[mine["id"]]["prerequisites"], [])

    def test_stale_revision_is_refused_with_409(self) -> None:
        """A link edit based on an older read changes nothing."""
        first, second = task(), task()
        self.confirm(first, second)
        seen = self.tasks()[second["id"]]["revision"]
        self.confirm(second | {"minutes": 90})  # Another tab edits first.
        res = self.link(second, first, revision=seen)
        self.assertEqual(res.status_code, 409)
        self.assertEqual(self.tasks()[second["id"]]["prerequisites"], [])
        current = self.tasks()[second["id"]]["revision"]
        self.assertEqual(self.link(second, first, revision=current).status_code, 200)

    def test_needs_a_change_and_unique_prerequisites(self) -> None:
        """An empty body or a repeated id is a 422."""
        first, second = task(), task()
        self.confirm(first, second)
        url = f"{BASE}/tasks/{second['id']}"
        self.assertEqual(self.client.patch(url, json={}).status_code, 422)
        self.assertEqual(self.link(second, first, first).status_code, 422)

    def test_priority_and_prerequisites_together_bump_once(self) -> None:
        """One PATCH is one write."""
        first, second = task(), task()
        self.confirm(first, second)
        seen = self.tasks()[second["id"]]["revision"]
        res = self.link(second, first, priority="high", revision=seen)
        self.assertEqual(
            res.json(),
            {"priority": "high", "kind": "assignment", "prerequisites": [first["id"]]},
        )
        self.assertGreater(self.tasks()[second["id"]]["revision"], seen)

    def test_deleting_a_task_restitches_its_dependents(self) -> None:
        """Removing the middle of A -> B -> C keeps C after A."""
        a, b, c = task(title="A"), task(title="B"), task(title="C")
        self.confirm(a, b, c)
        self.link(b, a)
        self.link(c, b)
        self.assertEqual(self.client.delete(f"{BASE}/tasks/{b['id']}").status_code, 204)
        saved = self.tasks()
        self.assertEqual(saved[c["id"]]["prerequisites"], [a["id"]])
        with closing(sqlite3.connect(self.db)) as db:
            rows = db.execute("SELECT task,prerequisite FROM intake_links").fetchall()
        self.assertEqual(rows, [(c["id"], a["id"])])


class StageTests(LinkCase):
    """Stages split an assignment into an ordered chain of tasks."""

    def setUp(self) -> None:
        """Save a ten-hour research paper."""
        super().setUp()
        self.paper = task(title="Research paper", minutes=600, priority="high")
        self.confirm(self.paper)

    def stages(self) -> list[dict[str, Any]]:
        """Return the paper's stages in order."""
        found = [t for t in self.tasks().values() if t["parent"] == self.paper["id"]]
        return sorted(found, key=lambda t: t["stage"])

    def test_stages_chain_in_order_and_move_time_out_of_the_parent(self) -> None:
        """Each stage follows the last; the paper's own step comes after all."""
        for title, minutes in (("Pick topic", 60), ("Outline", 120), ("Draft", 300)):
            res = self.add_stage(self.paper, title, minutes=minutes)
            self.assertEqual(res.status_code, 201, res.text)
        body = self.add_stage(self.paper, "Revise", minutes=120).json()
        self.assertEqual(body["moved_minutes"], 90)
        self.assertEqual(body["parent_minutes"], 30)
        stages = self.stages()
        self.assertEqual(
            [s["title"] for s in stages], ["Pick topic", "Outline", "Draft", "Revise"]
        )
        self.assertEqual([s["stage"] for s in stages], [1, 2, 3, 4])
        self.assertEqual(stages[0]["prerequisites"], [])
        for earlier, later in pairwise(stages):
            self.assertEqual(later["prerequisites"], [earlier["id"]])
        paper = self.tasks()[self.paper["id"]]
        self.assertEqual(paper["prerequisites"], [stages[-1]["id"]])
        self.assertIsNone(paper["stage"])
        self.assertEqual(paper["estimated_minutes"], 30)
        # Stages inherit the paper's deadline, course and priority by default.
        self.assertEqual({s["due"] for s in stages}, {paper["due"]})
        self.assertEqual({s["priority"] for s in stages}, {"high"})
        self.assertEqual({s["course"] for s in stages}, {self.paper["course"]})

    def test_a_stage_may_have_its_own_earlier_deadline(self) -> None:
        """A stage due later than its assignment is refused."""
        res = self.add_stage(self.paper, "Outline", due="2026-12-06T12:00")
        self.assertEqual(res.status_code, 201)
        self.assertEqual(self.stages()[0]["due"], "2026-12-06T17:00:00+00:00")
        late = self.add_stage(self.paper, "Draft", due="2026-12-11T12:00")
        self.assertEqual(late.status_code, 422)
        self.assertIn("after the assignment", late.json()["detail"])

    def test_assignment_is_never_saved_due_before_its_stages(self) -> None:
        """Moving the deadline before a stage's, either way round, is a 422."""
        outline = self.add_stage(self.paper, "Outline", due="2026-12-08T12:00")
        stage = self.tasks()[outline.json()["id"]]
        before = self.tasks()
        early = self.confirm(self.paper | {"due": "2026-12-07T12:00"})
        self.assertEqual(early.status_code, 422, early.text)
        self.assertIn("before one of its stages", early.json()["detail"])
        late = self.confirm(
            {**self.paper, "id": stage["id"], "title": "Outline"}
            | {"due": "2026-12-11T12:00"}
        )
        self.assertEqual(late.status_code, 422, late.text)
        self.assertEqual(self.tasks(), before)
        # Still after the stage, or level with it, is fine.
        for due in ("2026-12-09T12:00", "2026-12-08T12:00"):
            with self.subTest(due=due):
                res = self.confirm(self.paper | {"due": due})
                self.assertEqual(res.status_code, 200, res.text)

    def test_stale_parent_revision_and_nested_stages_are_refused(self) -> None:
        """A stage can't have stages, and an old read gets a 409."""
        self.confirm(self.paper | {"minutes": 540})
        self.assertEqual(self.add_stage(self.paper, "Old", revision=1).status_code, 409)
        stage = self.add_stage(self.paper, "Outline", revision=2).json()
        nested = self.add_stage({"id": stage["id"]}, "Sub-outline")
        self.assertEqual(nested.status_code, 422)
        missing = self.add_stage(task(), "Nowhere")
        self.assertEqual(missing.status_code, 404)

    def test_every_stage_whose_links_change_gets_a_new_revision(self) -> None:
        """Rebuilding the chain bumps a stage it relinks, so stale edits 409."""
        first = self.add_stage(self.paper, "A").json()["id"]
        second = self.add_stage(self.paper, "B").json()["id"]
        self.link({"id": second})  # Clear B's link to A.
        seen = self.tasks()[second]["revision"]
        self.add_stage(self.paper, "C")  # Rebuilds B after A.
        saved = self.tasks()
        self.assertEqual(saved[second]["prerequisites"], [first])
        self.assertGreater(saved[second]["revision"], seen)
        stale = self.link({"id": second}, revision=seen)
        self.assertEqual(stale.status_code, 409)

    def test_order_follows_links_through_other_tasks(self) -> None:
        """B -> X -> A numbers B before A even with A's earlier title."""
        a = self.add_stage(self.paper, "A").json()["id"]
        b = self.add_stage(self.paper, "B").json()["id"]
        outside = task(title="Library visit")
        self.confirm(outside)
        self.link({"id": b})
        self.link(outside, {"id": b})
        self.link({"id": a}, outside)
        self.assertEqual([s["title"] for s in self.stages()], ["B", "A"])
        # Adding a stage keeps that order instead of looping.
        self.assertEqual(self.add_stage(self.paper, "C").status_code, 201)
        self.assertEqual([s["title"] for s in self.stages()], ["B", "A", "C"])

    def test_stage_count_is_capped(self) -> None:
        """An assignment holds at most MAX_STAGES stages."""
        for number in range(MAX_STAGES):
            self.add_stage(self.paper, f"Step {number}", minutes=30)
        res = self.add_stage(self.paper, "One more", minutes=30)
        self.assertEqual(res.status_code, 422)

    def test_reorder_rewrites_the_chain_atomically(self) -> None:
        """PUT puts stages in a new order and refuses a stale list."""
        ids = [self.add_stage(self.paper, t).json()["id"] for t in "ABC"]
        url = f"{BASE}/tasks/{self.paper['id']}/stages"
        res = self.client.put(url, json={"order": [ids[2], ids[0], ids[1]]})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual([s["title"] for s in self.stages()], ["C", "A", "B"])
        self.assertEqual(self.tasks()[self.paper["id"]]["prerequisites"], [ids[1]])
        stale = self.client.put(url, json={"order": ids[:2]})
        self.assertEqual(stale.status_code, 409)
        revision = self.tasks()[self.paper["id"]]["revision"]
        old = self.client.put(url, json={"order": ids, "revision": revision - 1})
        self.assertEqual(old.status_code, 409)
        self.assertEqual([s["title"] for s in self.stages()], ["C", "A", "B"])

    def test_deleting_a_stage_keeps_the_rest_in_order(self) -> None:
        """The chain closes over a removed stage."""
        ids = [self.add_stage(self.paper, t).json()["id"] for t in "ABC"]
        self.client.delete(f"{BASE}/tasks/{ids[1]}")
        stages = self.stages()
        self.assertEqual([s["title"] for s in stages], ["A", "C"])
        self.assertEqual([s["stage"] for s in stages], [1, 2])
        self.assertEqual(stages[1]["prerequisites"], [ids[0]])

    def test_deleting_the_assignment_removes_its_stages(self) -> None:
        """Stages are part of their assignment."""
        stage = self.add_stage(self.paper, "Outline").json()
        self.log({"id": stage["id"]}, 15)
        self.client.delete(f"{BASE}/tasks/{self.paper['id']}")
        self.assertEqual(self.tasks(), {})
        self.assertEqual(self.logged_total(), 15)  # Still counts for the day.
        with closing(sqlite3.connect(self.db)) as db:
            links = db.execute("SELECT COUNT(*) FROM intake_links").fetchone()[0]
        self.assertEqual(links, 0)

    def test_clear_finished_keeps_an_assignment_with_open_stages(self) -> None:
        """A finished stage is cleared; its unfinished parent and siblings stay."""
        first = self.add_stage(self.paper, "Topic", minutes=30).json()
        second = self.add_stage(self.paper, "Outline", minutes=30).json()
        self.log({"id": first["id"]}, 30)
        res = self.client.post(
            BASE + "/tasks/clear-finished",
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.assertEqual(res.json(), {"removed": 1})
        saved = self.tasks()
        self.assertEqual(saved[second["id"]]["prerequisites"], [])
        self.assertEqual(saved[second["id"]]["stage"], 1)

    def test_migration_adds_links_and_parents(self) -> None:
        """A version-three database upgrades in place."""
        old = self.db.with_name("old.db")
        with closing(sqlite3.connect(old)) as db, db:
            for step in api.MIGRATIONS[:3]:
                for statement in step:
                    db.execute(statement)
            db.execute("PRAGMA user_version = 3")
        with closing(sqlite3.connect(old)) as db:
            api.migrate(db)
            columns = {r[1] for r in db.execute("PRAGMA table_info(intake_tasks)")}
            db.execute("SELECT owner,task,prerequisite FROM intake_links")
        self.assertIn("parent", columns)


class GraphHelperTests(StorageCase):
    """Pure helpers behind the routes."""

    def test_without_restitches_through_several_removed_tasks(self) -> None:
        """Removing B and C from A -> B -> C -> D leaves A -> D."""
        graph = {"b": {"a"}, "c": {"b"}, "d": {"c"}}
        self.assertEqual(without(graph, ["b", "c"]), {"d": {"a"}})

    def test_unordered_stages_fall_back_to_due_then_title(self) -> None:
        """Ties break deterministically."""
        rows = [
            StageRow("x", "p", FUTURE, "Zed"),
            StageRow("y", "p", FUTURE, "Alpha"),
            StageRow("z", "p", "2026-12-01T00:00", "Late"),
        ]
        self.assertEqual(stage_positions(rows, {"z": {"x"}}), {"y": 1, "x": 2, "z": 3})
