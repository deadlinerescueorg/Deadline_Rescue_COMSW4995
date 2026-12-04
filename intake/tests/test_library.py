"""Saved document text: staged at parse, kept on confirm, limited and deletable."""

import logging
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from evaluation.intake.make_pdfs import render
from intake import api, library
from intake.api import COOKIE_NAME, app, document_pieces

BASE = "/api/intake"
NOW = datetime(2026, 12, 3, 17, tzinfo=UTC)
SYLLABUS = (
    "COMS W4111 Databases\n"
    "Late Policy\n"
    "Work submitted after the deadline loses ten percent per day.\n"
    "Exams\n"
    "The final exam is cumulative.\n"
    + "".join(f"Week {n}: reading and discussion.\n" for n in range(1, 21))
    + "Problem Set 1 due Dec 10, 2026 at 5 PM\n"
)
MARKER = "zebra-marker-phrase"


class LibraryCase(unittest.TestCase):
    """A throwaway database, a frozen clock and two signed-in students."""

    def setUp(self) -> None:
        """Create the database and the first browser."""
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
        self.client = self.browser()

    def browser(self) -> TestClient:
        """Return a client with a fresh workspace."""
        client = TestClient(app)
        client.get(BASE + "/workspace")
        self.addCleanup(client.close)
        return client

    def parse(
        self, text: str = SYLLABUS, client: TestClient | None = None
    ) -> list[dict[str, Any]]:
        """Parse pasted text and return the drafts."""
        res = (client or self.client).post(
            BASE + "/parse/text",
            json={"text": text, "timezone": "UTC"},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        res.raise_for_status()
        drafts: list[dict[str, Any]] = res.json()
        return drafts

    def confirm(
        self, drafts: list[dict[str, Any]], client: TestClient | None = None
    ) -> dict[str, int]:
        """Confirm drafts as the browser would (every field is passed back)."""
        tasks = [
            {
                **d,
                "id": str(uuid4()),
                "minutes": 60,
                "due": d["due"] or "2026-12-10T17:00",
            }
            for d in drafts
        ]
        res = (client or self.client).post(
            BASE + "/confirm", json={"timezone": "UTC", "tasks": tasks}
        )
        res.raise_for_status()
        out: dict[str, int] = res.json()
        return out

    def documents(self, client: TestClient | None = None) -> list[dict[str, Any]]:
        """List saved documents."""
        res = (client or self.client).get(BASE + "/documents")
        res.raise_for_status()
        out: list[dict[str, Any]] = res.json()
        return out

    def rows(
        self,
        table: Literal["intake_documents", "intake_document_chunks", "intake_tasks"],
    ) -> int:
        """Count every row of an intake table, whoever owns it."""
        queries = {
            "intake_documents": "SELECT COUNT(*) FROM intake_documents",
            "intake_document_chunks": "SELECT COUNT(*) FROM intake_document_chunks",
            "intake_tasks": "SELECT COUNT(*) FROM intake_tasks",
        }
        with closing(sqlite3.connect(self.path)) as db:
            return int(db.execute(queries[table]).fetchone()[0])

    def owner(self, client: TestClient | None = None) -> str:
        """Return a client's workspace id."""
        return (client or self.client).cookies[COOKIE_NAME]


class KeepOnConfirmTests(LibraryCase):
    """Text is kept when drafts are confirmed, not when a file is parsed."""

    def test_unconfirmed_upload_is_not_saved(self) -> None:
        """A parsed document is pending: unlisted and unsearchable."""
        drafts = self.parse()
        self.assertTrue(drafts[0]["document"])
        self.assertEqual(self.documents(), [])
        self.assertEqual(document_pieces(self.owner(), ""), [])

    def test_confirming_saves_the_whole_document(self) -> None:
        """Every page is searchable, not just the draft's excerpt."""
        drafts = self.parse()
        result = self.confirm(drafts)
        self.assertEqual(result["documents_kept"], 1)
        (saved,) = self.documents()
        self.assertEqual(
            (saved["name"], saved["course"], saved["pages"]),
            ("Pasted instructions", "COMS W4111", 1),
        )
        text = " ".join(p.text for p in document_pieces(self.owner()))
        self.assertIn("loses ten percent per day", text)
        self.assertNotIn("loses ten percent", drafts[0]["excerpt"])

    def test_pdf_pages_keep_their_page_numbers(self) -> None:
        """Chunks remember the page they came from."""
        data = render(
            "COMS W4111 Databases\nLab 1 due Dec 10, 2026 at 5 PM\fLate work: zero."
        )
        res = self.client.post(
            BASE + "/parse/pdf",
            files={"file": ("syllabus.pdf", data)},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.confirm(res.json())
        pages = {p.page: p.source for p in document_pieces(self.owner())}
        self.assertEqual(pages, {1: "syllabus.pdf", 2: "syllabus.pdf"})

    def test_same_text_is_stored_once(self) -> None:
        """Parsing and confirming identical text twice keeps one document."""
        self.confirm(self.parse())
        self.confirm(self.parse())
        self.assertEqual(len(self.documents()), 1)
        self.assertEqual(self.rows("intake_documents"), 1)

    def test_no_text_is_logged(self) -> None:
        """Neither parsing nor confirming writes document text to the logs."""
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("probe").debug("start")
            self.confirm(self.parse(SYLLABUS + "\n" + MARKER))
        self.assertNotIn(MARKER, "\n".join(logs.output))

    def test_pending_documents_expire_and_are_capped(self) -> None:
        """Stray uploads are dropped after a day, and only a few are held."""
        for n in range(library.MAX_PENDING + 2):
            self.parse(f"{SYLLABUS}\nVersion {n}")
        self.assertEqual(self.rows("intake_documents"), library.MAX_PENDING)
        self.now = NOW + timedelta(hours=library.PENDING_HOURS + 1)
        self.parse("A different document\nHW 1 due Dec 10, 2026 at 5 PM")
        self.assertEqual(self.rows("intake_documents"), 1)
        self.assertEqual(self.rows("intake_document_chunks"), 2 - 1)

    def test_confirming_an_expired_upload_does_not_keep_it(self) -> None:
        """Pending text past its window is dropped even if nothing purged it."""
        drafts = self.parse()
        self.now = NOW + timedelta(hours=library.PENDING_HOURS + 1)
        result = self.confirm(drafts)
        self.assertEqual(
            (result["documents_kept"], result["documents_skipped"]), (0, 1)
        )
        self.assertEqual(self.documents(), [])
        self.assertEqual(self.rows("intake_document_chunks"), 0)

    def test_expired_staging_keeps_the_assignments(self) -> None:
        """Confirming after the pending window saves tasks, not the text."""
        drafts = self.parse()
        self.now = NOW + timedelta(hours=library.PENDING_HOURS + 1)
        self.parse("Other\nHW 1 due Dec 10, 2026 at 5 PM")
        result = self.confirm(drafts)
        self.assertEqual(
            (
                result["confirmed"],
                result["documents_kept"],
                result["documents_skipped"],
            ),
            (len(drafts), 0, 1),
        )
        self.assertEqual(self.documents(), [])


class PendingStagingTests(LibraryCase):
    """Pending text is purged for every owner, and staging is serialised."""

    def pending(self) -> int:
        """Count pending documents of every owner."""
        with closing(sqlite3.connect(self.path)) as db:
            return int(
                db.execute(
                    "SELECT COUNT(*) FROM intake_documents WHERE saved=0"
                ).fetchone()[0]
            )

    def test_another_owners_upload_purges_expired_pending_text(self) -> None:
        """A student who never returns does not keep unconfirmed text forever."""
        self.parse()
        other = self.browser()
        self.now += timedelta(hours=library.PENDING_HOURS, minutes=1)
        self.parse(SYLLABUS + "\nSecond", client=other)
        self.assertEqual(self.pending(), 1)
        self.assertEqual(self.rows("intake_documents"), 1)
        with closing(sqlite3.connect(self.path)) as db:
            (owners,) = db.execute(
                "SELECT COUNT(DISTINCT owner) FROM intake_document_chunks"
            ).fetchone()
        self.assertEqual(owners, 1)

    def test_a_confirmation_purges_expired_pending_text_too(self) -> None:
        """Confirming (not only uploading) clears other owners' expired text."""
        self.parse()
        other = self.browser()
        drafts = self.parse(SYLLABUS + "\nSecond", client=other)
        self.now += timedelta(hours=library.PENDING_HOURS - 1)
        self.parse(SYLLABUS + "\nThird", client=other)
        self.now += timedelta(hours=2)
        self.confirm(drafts, other)
        self.assertEqual(self.pending(), 1)

    def test_parse_routes_require_the_csrf_header(self) -> None:
        """Parsing stages documents, so a write without the header is a 403."""
        text = self.client.post(BASE + "/parse/text", json={"text": SYLLABUS})
        pdf = self.client.post(BASE + "/parse/pdf", files={"file": ("a.pdf", b"x")})
        self.assertEqual((text.status_code, pdf.status_code), (403, 403))
        self.assertEqual(self.rows("intake_documents"), 0)

    def test_resaving_a_task_does_not_keep_a_pending_document(self) -> None:
        """An edit that carries a revision never makes pending text durable."""
        drafts = self.parse()
        self.confirm(drafts)
        (saved,) = self.documents()
        self.client.delete(f"{BASE}/documents/{saved['id']}").raise_for_status()
        self.parse()  # The same text is pending again.
        (task,) = self.client.get(BASE + "/workspace").json()["tasks"][:1]
        edit = {**drafts[0], "id": task["id"], "minutes": 70, "due": "2026-12-10T17:00"}
        res = self.client.post(
            BASE + "/confirm",
            json={
                "timezone": "UTC",
                "tasks": [edit | {"revision": task["revision"]}],
            },
            headers={"X-Requested-With": "deadline-rescue"},
        )
        res.raise_for_status()
        self.assertEqual(self.documents(), [])

    def test_workspace_delete_clears_the_revision_counter(self) -> None:
        """Erasing a workspace leaves no row for its owner id."""
        self.confirm(self.parse())
        self.client.delete(BASE + "/workspace").raise_for_status()
        with closing(sqlite3.connect(self.path)) as db:
            (left,) = db.execute("SELECT COUNT(*) FROM intake_revisions").fetchone()
        self.assertEqual(left, 0)

    def test_stage_takes_the_write_lock_first(self) -> None:
        """The pending count is read under ``BEGIN IMMEDIATE``."""
        statements: list[str] = []
        with closing(sqlite3.connect(self.path)) as db:
            api.migrate(db)
            db.set_trace_callback(statements.append)
            library.stage(db, "o", "a", ["text"], NOW)
            db.commit()
        self.assertEqual(statements[0], "BEGIN IMMEDIATE")

    def test_concurrent_stages_keep_the_pending_cap_and_every_id(self) -> None:
        """Parallel uploads never exceed the cap; a duplicate gets the same id."""
        with closing(sqlite3.connect(self.path)) as db:
            api.migrate(db)
        texts = [f"document {n % 8}" for n in range(16)]

        def stage(text: str) -> str | None:
            with closing(sqlite3.connect(self.path, timeout=20)) as db, db:
                return library.stage(db, "o", "n", [text], NOW)

        with ThreadPoolExecutor(8) as pool:
            ids = list(pool.map(stage, texts))
        self.assertEqual(ids, [library.digest([t]) for t in texts])
        self.assertEqual(self.pending(), library.MAX_PENDING)

    def test_listing_reports_characters_not_bytes(self) -> None:
        """A multi-byte document is counted in characters."""
        text = SYLLABUS + "Café, évaluation finale: naïve résumé.\n"
        self.confirm(self.parse(text))
        (saved,) = self.documents()
        self.assertEqual(saved["characters"], len(text))
        self.assertGreater(len(text.encode()), len(text))


class LimitTests(LibraryCase):
    """Caps skip the text, never the assignments."""

    def test_oversized_document_is_never_staged(self) -> None:
        """A document over the character cap is not stored."""
        with closing(sqlite3.connect(self.path)) as db:
            api.migrate(db)
            self.assertIsNone(
                library.stage(db, "o", "big", ["x " * library.MAX_DOCUMENT_CHARS], NOW)
            )
            self.assertIsNone(library.stage(db, "o", "blank", ["  \n "], NOW))

    def test_document_count_cap(self) -> None:
        """Past the count cap a document is skipped and its tasks still save."""
        with patch.object(library, "MAX_DOCUMENTS", 1):
            self.confirm(self.parse())
            result = self.confirm(self.parse(SYLLABUS + "\nSecond file"))
        self.assertEqual(
            (result["documents_kept"], result["documents_skipped"]), (0, 1)
        )
        self.assertEqual(len(self.documents()), 1)
        self.assertEqual(self.rows("intake_documents"), 1)

    def test_total_size_cap(self) -> None:
        """The owner's stored text is bounded in bytes."""
        with patch.object(library, "MAX_LIBRARY_BYTES", len(SYLLABUS) + 5):
            self.confirm(self.parse())
            result = self.confirm(self.parse(SYLLABUS + "\nMore"))
        self.assertEqual(result["documents_skipped"], 1)

    def test_caps_are_per_owner(self) -> None:
        """One student's documents do not use another's allowance."""
        other = self.browser()
        with patch.object(library, "MAX_DOCUMENTS", 1):
            self.confirm(self.parse())
            result = self.confirm(self.parse(client=other), other)
        self.assertEqual(result["documents_kept"], 1)


class DeleteTests(LibraryCase):
    """Deleting removes text; other students are untouched."""

    def test_delete_document_removes_its_text_only(self) -> None:
        """The assignment and its excerpt remain; the chunks go."""
        drafts = self.parse()
        self.confirm(drafts)
        (saved,) = self.documents()
        res = self.client.delete(f"{BASE}/documents/{saved['id']}")
        self.assertEqual(res.status_code, 204)
        self.assertEqual(self.documents(), [])
        self.assertEqual(self.rows("intake_document_chunks"), 0)
        self.assertEqual(self.rows("intake_tasks"), len(drafts))
        self.assertEqual(
            self.client.delete(f"{BASE}/documents/{saved['id']}").status_code, 404
        )

    def test_delete_rejects_a_malformed_id(self) -> None:
        """Only 64 hex characters are accepted."""
        self.assertEqual(self.client.delete(BASE + "/documents/nope").status_code, 422)

    def test_workspace_delete_clears_saved_and_pending_text(self) -> None:
        """Clearing data removes every document of that owner."""
        self.confirm(self.parse())
        self.parse(SYLLABUS + "\nPending only")
        other = self.browser()
        self.confirm(self.parse(client=other), other)
        self.assertEqual(self.client.delete(BASE + "/workspace").status_code, 204)
        self.assertEqual(self.rows("intake_documents"), 1)
        self.assertEqual(self.documents(other)[0]["name"], "Pasted instructions")

    def test_other_students_cannot_list_search_or_delete(self) -> None:
        """Workspace isolation holds for listing, deleting and searching."""
        self.confirm(self.parse())
        (saved,) = self.documents()
        other = self.browser()
        self.assertEqual(self.documents(other), [])
        self.assertEqual(document_pieces(self.owner(other)), [])
        self.assertEqual(
            other.delete(f"{BASE}/documents/{saved['id']}").status_code, 404
        )
        self.assertEqual(len(self.documents()), 1)
        # Their own copy of identical text is a separate, independent row.
        self.confirm(self.parse(client=other), other)
        self.client.delete(f"{BASE}/documents/{saved['id']}")
        self.assertEqual(len(self.documents(other)), 1)


class FallbackTests(LibraryCase):
    """Work saved before documents were kept is still searchable."""

    def test_excerpt_is_used_when_no_document_is_saved(self) -> None:
        """Tasks without a saved document contribute their excerpts."""
        task = {
            "id": str(uuid4()),
            "title": "Lab",
            "course": "CHEM 101",
            "due": "2026-12-10T17:00",
            "minutes": 30,
            "priority": "normal",
            "source": "old.pdf",
            "page": 3,
            "excerpt": "Old excerpt about lab safety goggles.",
        }
        self.client.post(
            BASE + "/confirm", json={"timezone": "UTC", "tasks": [task]}
        ).raise_for_status()
        (piece,) = document_pieces(self.owner())
        self.assertEqual((piece.source, piece.page), ("old.pdf", 3))

    def test_document_covering_two_courses_is_found_under_both(self) -> None:
        """Assignments from one file in different courses all see its text."""
        first, second = self.parse(SYLLABUS + "Lab 2 due Dec 11, 2026 at 5 PM\n")[:2]
        self.assertTrue(first["document"] == second["document"])
        self.confirm([first, {**second, "course": "MATH UN1101"}])
        for course in ("COMS W4111", "MATH 1101"):
            text = " ".join(p.text for p in document_pieces(self.owner(), course))
            self.assertIn("loses ten percent", text, course)

    def test_pieces_know_the_page_of_each_part(self) -> None:
        """Every piece carries the text of each page for quote attribution."""
        data = render(
            "COMS W4111 Databases\nLab 1 due Dec 10, 2026 at 5 PM\fLate work: zero."
        )
        res = self.client.post(
            BASE + "/parse/pdf",
            files={"file": ("s.pdf", data)},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.confirm(res.json())
        (piece, *_) = document_pieces(self.owner())
        self.assertEqual([p for p, _ in piece.page_texts], [1, 2])

    def test_saved_document_replaces_its_excerpts(self) -> None:
        """A task whose document is saved does not also add its excerpt."""
        self.confirm(self.parse())
        pieces = document_pieces(self.owner())
        self.assertTrue(all(p.document.startswith("COMS W4111") for p in pieces))
        self.assertEqual({p.source for p in pieces}, {"Pasted instructions"})

    def test_migration_upgrades_a_version_one_database(self) -> None:
        """An existing database gains the document tables and keeps its tasks."""
        old = self.path.with_name("old.db")
        with closing(sqlite3.connect(old)) as db, db:
            for statement in api.MIGRATIONS[0]:
                db.execute(statement)
            db.execute("PRAGMA user_version = 1")
            db.execute(
                "INSERT INTO intake_tasks VALUES ('o','t','T','C',"
                "'2026-12-10T00:00:00+00:00','UTC',30,'normal','s.pdf',1,'old')"
            )
        with closing(sqlite3.connect(old)) as db:
            api.migrate(db)
            version = db.execute("PRAGMA user_version").fetchone()[0]
            document = db.execute("SELECT document FROM intake_tasks").fetchone()[0]
            kept = db.execute("SELECT COUNT(*) FROM intake_documents").fetchone()[0]
        self.assertEqual((version, document, kept), (len(api.MIGRATIONS), None, 0))
