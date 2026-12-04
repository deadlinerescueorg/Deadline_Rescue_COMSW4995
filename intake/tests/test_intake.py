"""End-to-end regression tests for the intake API using the bundled examples.

These walk the student workflow: extract drafts, review and confirm them, and
import a recurring class calendar, checking persistence and workspace isolation.
"""

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from httpx2 import Response

from intake.api import app
from intake.calendars import busy_intervals
from intake.documents import extract
from intake.tests.inline_sandbox import use_inline_sandbox

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
BASE = "/api/intake"


class IntakeTests(unittest.TestCase):
    """Happy-path intake workflow against a temporary database."""

    def setUp(self) -> None:
        """Point the API at a throwaway SQLite database."""
        use_inline_sandbox(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, DEADLINE_DB=str(Path(tmp.name) / "data.db"))
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)

    def state(self) -> dict[str, list[dict[str, Any]]]:
        """Return the current browser workspace."""
        body: dict[str, list[dict[str, Any]]] = self.client.get(
            BASE + "/workspace"
        ).json()
        return body

    def drafts(self) -> list[dict[str, Any]]:
        """Extract drafts from the example assignment text."""
        rows: list[dict[str, Any]] = self.client.post(
            BASE + "/parse/text",
            json={"text": (EXAMPLES / "assignments.txt").read_text()},
            headers={"X-Requested-With": "deadline-rescue"},
        ).json()
        return rows

    def calendar(self, data: bytes) -> Response:
        """Import ``data`` as classes.ics for the example window."""
        res: Response = self.client.post(
            BASE + "/calendar",
            data={"start": "2026-11-22", "timezone": "America/New_York"},
            files={"file": ("classes.ics", data)},
        )
        return res

    def test_review_evidence_and_confirmation(self) -> None:
        """Drafts keep evidence; confirmation is explicit, atomic and idempotent."""
        a, b = self.drafts()
        self.assertEqual(
            (a["course"], a["title"], a["due"]),
            ("COMS W4111", "Problem Set 3", "2026-11-29T17:00"),
        )
        self.assertIn("next Friday", b["excerpt"])
        self.assertEqual(b["due"], "")
        self.assertEqual(self.state()["tasks"], [])
        body: dict[str, Any] = {
            "timezone": "America/New_York",
            "tasks": [dict(a, minutes=90), dict(b, minutes=30)],
        }
        self.assertEqual(
            self.client.post(BASE + "/confirm", json=body).status_code, 422
        )
        self.assertEqual(self.state()["tasks"], [])
        body["tasks"][1].update(due="2026-11-27T17:00", title="Revised checkpoint")
        for _ in range(2):
            self.assertEqual(
                self.client.post(BASE + "/confirm", json=body).status_code, 200
            )
        tasks = self.state()["tasks"]
        self.assertEqual(
            [t["title"] for t in tasks], ["Revised checkpoint", "Problem Set 3"]
        )
        self.assertEqual(tasks[1]["due"], "2026-11-29T22:00:00+00:00")
        self.assertEqual(TestClient(app).get(BASE + "/workspace").json()["tasks"], [])

    def test_numeric_iso_and_continuation(self) -> None:
        """Unambiguous numeric/ISO dates parse; instructions join their task."""
        text = (
            "Essay due 11/29/2026 at 5 PM\n"
            "Submit your essay online.\n"
            "Lab due 2026-12-01T18:30"
        )
        tasks = extract([text], "Paste")
        self.assertEqual(
            [t["due"] for t in tasks], ["2026-11-29T17:00", "2026-12-01T18:30"]
        )
        self.assertIn("Submit your essay", tasks[0]["excerpt"])
        self.assertEqual(
            extract(["Essay due 01/02/2027 at 5 PM"], "Paste")[0]["due"], ""
        )

    def test_real_pdf_and_invalid_pdf(self) -> None:
        """PDF uploads keep file name and page; non-PDF bytes are rejected."""
        url = BASE + "/parse/pdf"
        rows = self.client.post(
            url,
            files={"file": ("course.pdf", (EXAMPLES / "assignments.pdf").read_bytes())},
            headers={"X-Requested-With": "deadline-rescue"},
        ).json()
        self.assertEqual(
            (rows[0]["source"], rows[0]["page"], rows[0]["due"]),
            ("course.pdf", 1, "2026-11-29T17:00"),
        )
        self.assertEqual(
            self.client.post(
                url,
                files={"file": ("fake.pdf", b"bad")},
                headers={"X-Requested-With": "deadline-rescue"},
            ).status_code,
            422,
        )

    def test_partial_conflicting_and_zoned_deadlines(self) -> None:
        """Incomplete, conflicting or zoned deadlines are left for review."""
        for raw in [
            "May 10",
            "next week",
            "2026-11-30",
            "2026-11-30 12:00 PST",
            "2026-11-30 or 2026-12-01",
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(extract(["Lab 2 due " + raw], "Paste")[0]["due"], "")

    def test_reimport_and_failed_replacement(self) -> None:
        """Reimports replace rows; failed imports keep the previous rows."""
        data = (EXAMPLES / "classes.ics").read_bytes()
        for _ in range(2):
            self.assertEqual(self.calendar(data).json()["count"], 3)
        self.assertEqual(self.calendar(b"broken").status_code, 422)
        rows = self.state()["busy"]
        self.assertEqual(
            [r["start"][:10] for r in rows], ["2026-11-23", "2026-11-30", "2026-12-02"]
        )
        self.assertEqual(TestClient(app).get(BASE + "/workspace").json()["busy"], [])

    def test_all_day_transparency_and_dst(self) -> None:
        """All-day events span the DST change; transparent events are free."""
        data = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:all-day
DTSTART;VALUE=DATE:20261101
DTEND;VALUE=DATE:20261102
END:VEVENT
BEGIN:VEVENT
UID:free
DTSTART:20261103T130000Z
DTEND:20261103T140000Z
TRANSP:TRANSPARENT
END:VEVENT
END:VCALENDAR"""
        self.assertEqual(
            busy_intervals(data.encode(), date(2026, 11, 1), "America/New_York"),
            [
                {
                    "start": "2026-11-01T04:00:00+00:00",
                    "end": "2026-11-02T05:00:00+00:00",
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
