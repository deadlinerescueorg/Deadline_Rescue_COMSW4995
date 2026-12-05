"""Grade weights through the API: suggested, stored with the document, deletable.

The weights table is staged with the parsed document, kept when the student
confirms drafts from it, listed with the saved document, and removed with it.
A suggested priority is only advice: what the student confirms is stored, and
saved tasks are never changed by a later parse.
"""

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from intake import api, library
from intake.api import MIGRATIONS, app

BASE = "/api/intake"
NOW = datetime(2026, 12, 3, 17, tzinfo=UTC)
SYLLABUS = (
    "COMS W4111 Databases\n"
    "Grading\n"
    "Problem sets 30%\n"
    "Final project 40%\n"
    "Midterm 20%\n"
    "Participation 10%\n"
    "Problem Set 1 due Dec 10, 2026 at 5 PM\n"
    "Problem Set 2 due Dec 11, 2026 at 5 PM\n"
    "Final Project Report due Dec 18, 2026 at 5 PM\n"
    "Reading response 4 due Dec 12, 2026 at 5 PM\n"
)


class WeightsCase(unittest.TestCase):
    """A throwaway database, a frozen clock and one signed-in student."""

    def setUp(self) -> None:
        """Create the database and the browser."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "data.db"
        self.now = NOW
        for patcher in (
            patch.dict(os.environ, DEADLINE_DB=str(self.path)),
            patch.object(api, "utc_now", lambda: self.now),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(app)
        self.client.get(BASE + "/workspace")
        self.addCleanup(self.client.close)

    def parse(self, text: str = SYLLABUS) -> list[dict[str, Any]]:
        """Parse pasted text and return the drafts."""
        res = self.client.post(
            BASE + "/parse/text",
            json={"text": text, "timezone": "UTC"},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        res.raise_for_status()
        drafts: list[dict[str, Any]] = res.json()
        return drafts

    def confirm(
        self, drafts: list[dict[str, Any]], priority: str | None = None
    ) -> None:
        """Confirm drafts as the browser would, passing every field back."""
        tasks = [
            {
                **d,
                "id": str(uuid4()),
                "minutes": 60,
                "due": d["due"] or "2026-12-10T17:00",
                **({"priority": priority} if priority else {}),
            }
            for d in drafts
        ]
        res = self.client.post(
            BASE + "/confirm", json={"timezone": "UTC", "tasks": tasks}
        )
        res.raise_for_status()

    def count(self, table: str = "intake_document_weights") -> int:
        """Count every row of ``table`` (fixed names only)."""
        queries = {
            "intake_document_weights": "SELECT COUNT(*) FROM intake_document_weights",
            "intake_documents": "SELECT COUNT(*) FROM intake_documents",
        }
        with closing(sqlite3.connect(self.path)) as db:
            return int(db.execute(queries[table]).fetchone()[0])

    def titled(self, drafts: list[dict[str, Any]], title: str) -> dict[str, Any]:
        """Return the draft with this title."""
        return next(d for d in drafts if d["title"] == title)


class SuggestionTests(WeightsCase):
    """Parsing offers a suggested priority and applies none."""

    def test_matched_drafts_carry_a_suggestion_and_keep_normal_priority(self) -> None:
        """The suggestion names its category, share and source quote."""
        drafts = self.parse()
        report = self.titled(drafts, "Final Project Report")
        self.assertEqual(report["priority"], "normal")
        suggestion = report["priority_suggestion"]
        self.assertEqual(suggestion["priority"], "high")
        self.assertEqual(suggestion["category"], "Final project")
        self.assertEqual(suggestion["quote"], "Final project 40%")
        self.assertEqual(suggestion["items"], 1)
        sets = self.titled(drafts, "Problem Set 1")["priority_suggestion"]
        self.assertEqual((sets["items"], sets["per_item"]), (2, 15.0))
        self.assertEqual(sets["priority"], "high")

    def test_unmatched_drafts_have_no_suggestion(self) -> None:
        """A draft no category clearly covers is left alone."""
        drafts = self.parse()
        self.assertNotIn(
            "priority_suggestion", self.titled(drafts, "Reading response 4")
        )

    def test_the_priority_the_student_confirms_is_stored(self) -> None:
        """Whatever priority comes back from review is what is saved."""
        drafts = self.parse()
        self.confirm(drafts, priority="low")
        tasks = self.client.get(BASE + "/workspace").json()["tasks"]
        self.assertTrue(tasks)
        self.assertTrue(all(t["priority"] == "low" for t in tasks))

    def test_a_later_parse_never_changes_a_saved_task(self) -> None:
        """Suggestions live on drafts only; saved tasks keep their priority."""
        self.confirm(self.parse(), priority="normal")
        before = self.client.get(BASE + "/workspace").json()["tasks"]
        self.parse()
        after = self.client.get(BASE + "/workspace").json()["tasks"]
        self.assertEqual(before, after)


class StorageTests(WeightsCase):
    """The weights table follows its document."""

    def test_pending_weights_are_staged_but_not_listed(self) -> None:
        """Nothing is listed until the student saves assignments."""
        self.parse()
        self.assertEqual(self.count(), 4)
        self.assertEqual(self.client.get(BASE + "/documents").json(), [])

    def test_confirming_lists_the_weights_with_the_document(self) -> None:
        """A saved document reports its grading table, quotes and pages."""
        self.confirm(self.parse())
        [saved] = self.client.get(BASE + "/documents").json()
        weights = {w["category"]: w for w in saved["weights"]}
        self.assertEqual(
            {k: v["percent"] for k, v in weights.items()},
            {
                "Problem sets": 30.0,
                "Final project": 40.0,
                "Midterm": 20.0,
                "Participation": 10.0,
            },
        )
        self.assertEqual(weights["Midterm"]["quote"], "Midterm 20%")
        self.assertEqual(weights["Midterm"]["page"], 1)

    def test_the_same_document_twice_stores_one_table(self) -> None:
        """Re-parsing identical text does not duplicate rows."""
        self.parse()
        self.confirm(self.parse())
        self.assertEqual(self.count(), 4)

    def test_deleting_the_document_deletes_its_weights(self) -> None:
        """No weights outlive their document."""
        self.confirm(self.parse())
        [saved] = self.client.get(BASE + "/documents").json()
        res = self.client.delete(f"{BASE}/documents/{saved['id']}")
        self.assertEqual(res.status_code, 204)
        self.assertEqual(self.count(), 0)

    def test_deleting_the_workspace_deletes_weights(self) -> None:
        """Workspace deletion clears saved and pending tables."""
        self.confirm(self.parse())
        self.parse(SYLLABUS + "Midterm exam due Dec 14, 2026 at 5 PM\n")
        self.assertGreater(self.count(), 0)
        self.client.delete(BASE + "/workspace")
        self.assertEqual(self.count(), 0)

    def test_expired_pending_weights_are_purged(self) -> None:
        """A stray upload's table goes with its text after a day."""
        self.parse()
        self.now = NOW + timedelta(hours=library.PENDING_HOURS + 1)
        self.parse("Other\nHW 1 due Dec 10, 2026 at 5 PM")
        self.assertEqual(self.count(), 0)

    def test_a_document_without_weights_stores_none(self) -> None:
        """Plain assignment lists add no rows."""
        self.confirm(self.parse("CS 101\nHW 1 due Dec 10, 2026 at 5 PM"))
        self.assertEqual(self.count(), 0)
        [saved] = self.client.get(BASE + "/documents").json()
        self.assertEqual(saved["weights"], [])


class MigrationTests(unittest.TestCase):
    """The weights table arrives as a new numbered step."""

    def test_an_older_database_gains_the_table(self) -> None:
        """A database at the previous version migrates without losing rows."""
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(sqlite3.connect(Path(directory) / "old.db")) as db,
        ):
            for step in MIGRATIONS[:-1]:
                for statement in step:
                    db.execute(statement)
            db.execute(f"PRAGMA user_version={len(MIGRATIONS) - 1}")
            db.execute(
                "INSERT INTO intake_documents(owner,id,name,course,pages,size,"
                "characters,saved,created) VALUES ('o','d','n','',1,1,1,1,'t')"
            )
            db.commit()
            api.migrate(db)
            self.assertEqual(
                db.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS)
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM intake_document_weights").fetchone()[
                    0
                ],
                0,
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM intake_documents").fetchone()[0], 1
            )
