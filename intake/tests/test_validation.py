"""Regression tests for intake input validation and error handling.

These complement ``test_intake.py`` (which walks the happy paths) by pinning
down every rejection the API, document extractor and calendar importer
promise: wrong file types, oversized uploads, unsafe deadlines, unsupported
calendar features and extractor limits.
"""

import os
import tempfile
import unittest
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx2 import Response
from pypdf import PageObject, PdfWriter

from intake.api import app
from intake.calendars import busy_intervals
from intake.documents import extract, pdf_pages, read_pdf
from intake.tests.inline_sandbox import use_inline_sandbox

BASE = "/api/intake"
NY = "America/New_York"


def ics(*events: str) -> bytes:
    """Wrap VEVENT bodies in a minimal VCALENDAR document."""
    body = "".join(f"BEGIN:VEVENT\n{e.strip()}\nEND:VEVENT\n" for e in events)
    return f"BEGIN:VCALENDAR\nVERSION:2.0\n{body}END:VCALENDAR\n".encode()


def blank_pdf(pages: int, *, locked: bool = False) -> bytes:
    """Build an in-memory PDF of blank pages, optionally password-locked."""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    if locked:
        writer.encrypt("test-only", algorithm="RC4-128")
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def task(**overrides: object) -> dict[str, Any]:
    """Return a valid confirmation payload entry, with optional overrides."""
    base: dict[str, Any] = {
        "id": str(uuid4()),
        "title": "Problem Set",
        "course": "COMS W4111",
        "due": "2026-11-29T17:00",
        "minutes": 60,
        "priority": "normal",
        "source": "Manual entry",
        "page": 1,
        "excerpt": "",
    }
    base.update(overrides)
    return base


class ApiValidationTests(unittest.TestCase):
    """HTTP-level rejections from the intake router."""

    def setUp(self) -> None:
        """Point the API at a throwaway SQLite database."""
        use_inline_sandbox(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, DEADLINE_DB=str(Path(tmp.name) / "data.db"))
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)

    def confirm(self, *tasks: dict[str, Any], tz: str = NY) -> Response:
        """POST a confirmation batch and return the response."""
        res: Response = self.client.post(
            BASE + "/confirm", json={"timezone": tz, "tasks": list(tasks)}
        )
        return res

    def test_wrong_extension_is_rejected(self) -> None:
        """Uploads must carry the expected file extension."""
        res = self.client.post(
            BASE + "/parse/pdf",
            files={"file": ("notes.txt", b"%PDF-1.4")},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["detail"], "Choose a .pdf file.")

    def test_oversized_pdf_is_rejected(self) -> None:
        """PDF uploads are capped at 5 MiB."""
        data = b"%PDF-" + b"0" * (5 * 1024 * 1024)
        res = self.client.post(
            BASE + "/parse/pdf",
            files={"file": ("big.pdf", data)},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.assertEqual(res.status_code, 413)

    def test_too_many_pasted_candidates_are_truncated_with_a_note(self) -> None:
        """Past 100 candidates the API returns 100 and says so in the notes."""
        text = "\n".join(f"Lab {i} due Friday" for i in range(101))
        res = self.client.post(
            BASE + "/parse/text",
            json={"text": text},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.assertEqual(res.status_code, 200)
        drafts = res.json()
        self.assertEqual(len(drafts), 100)
        self.assertIn("first 100", drafts[0]["note"])

    def test_invalid_timezone_is_rejected(self) -> None:
        """Confirmation requires a real IANA zone."""
        res = self.confirm(task(), tz="Mars/Olympus_Mons")
        self.assertEqual(res.status_code, 422)
        self.assertIn("IANA", res.json()["detail"])

    def test_offset_deadline_is_rejected(self) -> None:
        """Deadlines must be local wall-clock times, not offset-qualified."""
        res = self.confirm(task(due="2026-11-29T17:00:00+00:00"))
        self.assertEqual(res.status_code, 422)

    def test_repeated_clock_hour_is_rejected(self) -> None:
        """01:30 on the DST fall-back day happens twice in New York."""
        res = self.confirm(task(due="2026-11-01T01:30"))
        self.assertEqual(res.status_code, 422)
        self.assertIn("unambiguous", res.json()["detail"])

    def test_skipped_clock_hour_is_rejected(self) -> None:
        """02:30 on the DST spring-forward day never happens in New York."""
        res = self.confirm(task(due="2026-03-08T02:30"))
        self.assertEqual(res.status_code, 422)

    def test_workspace_task_limit(self) -> None:
        """A workspace holds at most 30 unfinished upcoming tasks."""
        far = task(due="2099-01-01T09:00")
        batch = [dict(far, id=str(uuid4())) for _ in range(31)]
        self.assertEqual(self.confirm(*batch[:30]).status_code, 200)
        res = self.confirm(batch[30])
        self.assertEqual(res.status_code, 422)
        self.assertIn("30 unfinished", res.json()["detail"])
        self.assertEqual(len(self.client.get(BASE + "/workspace").json()["tasks"]), 30)

    def test_zone_like_names_are_client_errors(self) -> None:
        """Zone directories and over-long names are 422s, not server errors."""
        for name in ("America", "Europe"):
            with self.subTest(name=name):
                for res in (
                    self.confirm(task(), tz=name),
                    self.import_calendar(tz=name),
                ):
                    self.assertEqual(res.status_code, 422)
                    self.assertIn("IANA", res.json()["detail"])
        long_name = "x" * 5000  # rejected by field limits or by the OS
        self.assertEqual(self.confirm(task(), tz=long_name).status_code, 422)
        self.assertEqual(self.import_calendar(tz=long_name).status_code, 422)

    def test_out_of_range_dates_are_client_errors(self) -> None:
        """Deadlines and windows at the edge of datetime's range are 422s."""
        res = self.confirm(task(due="9999-12-31T23:00"))
        self.assertEqual(res.status_code, 422)
        self.assertIn("deadline", res.json()["detail"])
        for start, tz in (("9999-12-31", NY), ("0001-01-01", "Etc/GMT-14")):
            with self.subTest(start=start):
                res = self.import_calendar(start=start, tz=tz)
                self.assertEqual(res.status_code, 422)
                self.assertIn("start date", res.json()["detail"])

    def import_calendar(self, start: str = "2026-11-22", tz: str = NY) -> Response:
        """POST an empty calendar for the window starting ``start``."""
        res: Response = self.client.post(
            BASE + "/calendar",
            data={"start": start, "timezone": tz},
            files={"file": ("c.ics", ics())},
        )
        return res

    def test_calendar_invalid_timezone(self) -> None:
        """Calendar import validates the zone before touching storage."""
        self.assertEqual(self.import_calendar(tz="Not/AZone").status_code, 422)


class CalendarTests(unittest.TestCase):
    """Pure-function behavior of ``busy_intervals``."""

    def busy(self, data: bytes) -> list[tuple[str, str]]:
        """Import ``data`` for the two weeks starting 2026-11-22 in New York."""
        rows = busy_intervals(data, date(2026, 11, 22), NY)
        return [(r["start"], r["end"]) for r in rows]

    def test_overlaps_merge_and_cancelled_events_are_skipped(self) -> None:
        """Overlapping events merge; cancelled ones never block time."""
        data = ics(
            "UID:a\nDTSTART:20261123T150000Z\nDTEND:20261123T160000Z",
            "UID:b\nDTSTART:20261123T153000Z\nDURATION:PT1H",
            "UID:c\nDTSTART:20261124T150000Z\nDTEND:20261124T160000Z\nSTATUS:CANCELLED",
        )
        self.assertEqual(
            self.busy(data),
            [("2026-11-23T15:00:00+00:00", "2026-11-23T16:30:00+00:00")],
        )

    def test_events_are_clipped_to_window(self) -> None:
        """Events crossing the window edge are truncated to it."""
        data = ics("UID:a\nDTSTART:20261122T030000Z\nDTEND:20261122T060000Z")
        self.assertEqual(
            self.busy(data),
            [("2026-11-22T05:00:00+00:00", "2026-11-22T06:00:00+00:00")],
        )

    def test_rejections(self) -> None:
        """Unsupported or malformed calendars raise ValueError with guidance."""
        cases = {
            "subdaily": (
                ics(
                    "UID:a\nDTSTART:20261123T150000Z\nDTEND:20261123T160000Z\n"
                    "RRULE:FREQ=HOURLY"
                ),
                "Subdaily",
            ),
            "byhour": (
                ics(
                    "UID:a\nDTSTART:20261123T150000Z\nDTEND:20261123T160000Z\n"
                    "RRULE:FREQ=DAILY;BYHOUR=9,10"
                ),
                "Subdaily",
            ),
            "missing uid": (
                ics("DTSTART:20261123T150000Z\nDTEND:20261123T160000Z"),
                "UID",
            ),
            "unknown tzid": (
                ics(
                    "UID:a\nDTSTART;TZID=Nowhere/Fake:20261123T150000\n"
                    "DTEND;TZID=Nowhere/Fake:20261123T160000"
                ),
                "time zone",
            ),
            "not a calendar": (
                b"BEGIN:VEVENT\nUID:a\nDTSTART:20261123T150000Z\nEND:VEVENT\n",
                "VCALENDAR",
            ),
            "garbage": (b"\x00\x01 not ical", "Invalid or unsupported"),
        }
        for name, (data, message) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, message):
                busy_intervals(data, date(2026, 11, 22), NY)

    def test_invalid_zone(self) -> None:
        """Unknown zone names are reported as ValueError."""
        with self.assertRaisesRegex(ValueError, "IANA"):
            busy_intervals(ics(), date(2026, 11, 22), "Bad/Zone")


class DocumentTests(unittest.TestCase):
    """Extractor notes, limits and PDF preflight checks."""

    def note(self, line: str) -> str:
        """Return the reviewer note produced for a single-line assignment."""
        return str(extract([line], "Paste")[0]["note"])

    def test_review_notes(self) -> None:
        """Each ambiguity produces a specific reviewer note."""
        self.assertIn("time zone", self.note("Lab 1 due 2026-11-30 12:00 PST"))
        self.assertIn("Numeric date", self.note("Lab 1 due 01/02/2027 5 PM"))
        self.assertIn("Multiple dates", self.note("Lab 1 due Nov 3, 2026 or Nov 4"))
        self.assertIn("Verify", self.note("Lab 1 due Nov 3, 2026 at 5 PM"))
        self.assertIn("Enter the full", self.note("Lab 1 due Friday"))

    def test_course_heading_and_previous_line_title(self) -> None:
        """``Course:`` headings set the course; bare due lines use the prior line."""
        rows = extract(
            ["Course: Data Science\nFinal write-up\nDue Dec 1, 2026 at 9 AM"], "Paste"
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["course"], "Data Science")
        self.assertEqual(rows[0]["title"], "Final write-up")
        self.assertEqual(rows[0]["due"], "2026-12-01T09:00")

    def test_limits(self) -> None:
        """Oversized inputs are rejected; runaway candidate counts are cut."""
        with self.assertRaisesRegex(ValueError, "80,000"):
            extract(["x" * 80_001], "Paste")
        many = extract(["\n".join(f"Lab {i} due Friday" for i in range(101))], "Paste")
        self.assertEqual(len(many), 100)

    def test_pdf_preflight(self) -> None:
        """Non-PDF bytes and unreadable PDFs produce friendly errors."""
        with self.assertRaisesRegex(ValueError, "selectable-text PDF"):
            pdf_pages(b"hello")
        with self.assertRaisesRegex(ValueError, "could not be read"):
            pdf_pages(b"%PDF-1.4 truncated")

    def test_pdf_limits(self) -> None:
        """Locked, oversized, text-heavy and scanned PDFs get specific guidance."""
        with self.assertRaisesRegex(ValueError, "unlocked PDF"):
            pdf_pages(blank_pdf(1, locked=True))
        with self.assertRaisesRegex(ValueError, "at most 50 pages"):
            pdf_pages(blank_pdf(51))
        with self.assertRaisesRegex(ValueError, "No selectable text"):
            pdf_pages(blank_pdf(2))
        with (
            patch.object(PageObject, "extract_text", return_value="x" * 40_001),
            self.assertRaisesRegex(ValueError, "shorter PDF"),
        ):
            read_pdf(blank_pdf(2))  # patches apply in-process only

    def test_pdf_library_value_errors_are_replaced(self) -> None:
        """Library ValueErrors from pypdf never reach the student verbatim."""
        boom = ValueError("internal detail")
        with (
            patch("intake.pdf.PdfReader", side_effect=boom),
            self.assertRaisesRegex(ValueError, "^The PDF could not be read"),
        ):
            read_pdf(b"%PDF-1.4")


if __name__ == "__main__":
    unittest.main()
