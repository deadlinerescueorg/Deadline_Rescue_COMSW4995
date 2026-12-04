"""Zoned deadlines converted to the workspace zone, and effort estimates.

The syllabus text below is what pypdf extracts from a realistic course PDF
used in a UI walkthrough: every deadline says "ET", and one assignment says
"Expect about 4 hours". Before these fixes all four deadlines came back blank
and no effort was pre-filled.
"""

import os
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from evaluation.intake.make_pdfs import render
from intake.api import app
from intake.documents import (
    NOTE_EFFORT,
    NOTE_ZONED,
    Candidate,
    DocumentError,
    extract,
    source_zone,
)
from intake.tests.inline_sandbox import use_inline_sandbox

SYLLABUS = (
    "COMS W4111 Introduction to Databases, Fall 2026\n"
    "Instructor: Prof. Rivera. Office hours Tuesdays 2-3 PM.\n"
    "Upcoming deadlines\n"
    "Problem Set 6 (SQL query optimization). "
    "Due Thursday, December 3, 2026 at 11:59 PM ET. Expect\n"
    "about 4 hours.\n"
    "Lab Report 4 (indexing benchmark). "
    "Due Friday, December 4, 2026 at 5:00 PM ET.\n"
    "Reading response 9: Due December 7, 2026, 9:00 AM ET.\n"
    "Final project report. Due Wednesday, December 9, 2026 at 11:59 PM ET. "
    "Submit on Courseworks as\n"
    "a single PDF.\n"
    "Late policy: 10% per day."
)

NEW_YORK = "America/New_York"


def one(text: str, timezone: str | None = NEW_YORK) -> Candidate:
    """Extract exactly one candidate from ``text`` for a workspace ``timezone``."""
    rows = extract([text], "Paste", timezone=timezone)
    if len(rows) != 1:
        raise AssertionError(f"expected one candidate, got {rows!r}")
    return rows[0]


class ZoneConversionTests(unittest.TestCase):
    """A deadline in a named zone is converted when the workspace zone is known."""

    def assert_due(self, line: str, due: str, timezone: str = NEW_YORK) -> None:
        """Assert that ``line`` pre-fills ``due`` in ``timezone``."""
        with self.subTest(line=line, timezone=timezone):
            row = one(line, timezone)
            self.assertEqual(row["due"], due)
            self.assertFalse(row["needs_date_review"])
            self.assertIn(timezone, row["note"])

    def assert_review(self, line: str, timezone: str | None = NEW_YORK) -> None:
        """Assert that ``line`` still asks the student to check the zone."""
        with self.subTest(line=line, timezone=timezone):
            row = one(line, timezone)
            self.assertEqual((row["due"], row["note"]), ("", NOTE_ZONED))
            self.assertTrue(row["needs_date_review"])

    def test_the_walkthrough_syllabus_fills_every_deadline(self) -> None:
        """All four "ET" deadlines are pre-filled for a New York workspace."""
        rows = extract([SYLLABUS], "syllabus.pdf", timezone=NEW_YORK)
        self.assertEqual(
            [(r["title"][:16], r["due"]) for r in rows],
            [
                ("Problem Set 6 (S", "2026-12-03T23:59"),
                ("Lab Report 4 (in", "2026-12-04T17:00"),
                ("Reading response", "2026-12-07T09:00"),
                ("Final project re", "2026-12-09T23:59"),
            ],
        )
        self.assertEqual([r["minutes"] for r in rows], [240, None, None, None])

    def test_general_zone_names_follow_daylight_saving(self) -> None:
        """ET, Eastern and Eastern Time mean New York time on that date."""
        for suffix in (" ET", " (ET)", " Eastern", " Eastern Time", ", ET"):
            self.assert_due(
                f"Lab 1 due Nov 29, 2026 at 5 PM{suffix}", "2026-11-29T17:00"
            )
            self.assert_due(
                f"Lab 1 due Jun 29, 2026 at 5 PM{suffix}", "2026-06-29T17:00"
            )

    def test_conversion_to_another_workspace_zone(self) -> None:
        """5 PM ET is 4 PM in Chicago; 11 PM PST on Nov 30 is 2 AM Dec 1 in New York."""
        self.assert_due(
            "Lab 1 due Nov 29, 2026 at 5 PM ET", "2026-11-29T16:00", "America/Chicago"
        )
        self.assert_due("Essay due November 30, 2026 at 11 PM PST", "2026-12-01T02:00")
        self.assert_due(
            "Lab 1 due Nov 29, 2026 at 5 PM Pacific Time", "2026-11-29T20:00"
        )
        self.assert_due("Lab 1 due Nov 29, 2026 at 5 PM CT", "2026-11-29T18:00")
        self.assert_due("Lab 1 due Nov 29, 2026 at 5 PM MT", "2026-11-29T19:00")

    def test_time_before_the_date(self) -> None:
        """``11:59 PM ET on Nov 29`` is converted like ``Nov 29 at 11:59 PM ET``."""
        self.assert_due("Lab 1 due 11:59 PM ET on Nov 29, 2026", "2026-11-29T23:59")
        self.assert_due("Lab 1 due 11:59 PM, ET, on Nov 29, 2026", "2026-11-29T23:59")

    def test_utc_and_numeric_offsets(self) -> None:
        """UTC, GMT and ``+05:30`` are exact offsets."""
        self.assert_due("Lab 1 due Nov 29, 2026 at 5 PM UTC", "2026-11-29T12:00")
        self.assert_due("Lab 1 due Nov 29, 2026 at 5 PM GMT", "2026-11-29T12:00")
        self.assert_due("Lab 1 due Nov 29, 2026 at 5 PM +05:30", "2026-11-29T06:30")

    def test_offsets_written_after_utc(self) -> None:
        """``UTC+05:30`` is that offset, not UTC; impossible offsets need review."""
        self.assert_due("Lab 1 due Nov 29, 2026 at 5 PM UTC+05:30", "2026-11-29T06:30")
        self.assert_due("Lab 1 due Nov 29, 2026 at 5 PM GMT-3", "2026-11-29T15:00")
        self.assert_review("Lab 1 due Nov 29, 2026 at 5 PM +24:00")
        self.assert_review("Lab 1 due Nov 29, 2026 at 5 PM +05:75")

    def test_offset_spacing_is_normalized_and_bounded(self) -> None:
        """Extra spaces before an offset still parse, and long runs stay fast."""
        # source_zone takes the naive local wall time of the deadline.
        wall = datetime(2026, 11, 29, 17, tzinfo=UTC).replace(tzinfo=None)
        self.assertEqual(
            source_zone("UTC   +05:30", wall), timezone(timedelta(hours=5, minutes=30))
        )
        started = time.perf_counter()
        self.assertEqual(
            source_zone("UTC" + " " * 50_000 + "+5", wall), timezone(timedelta(hours=5))
        )
        self.assertLess(time.perf_counter() - started, 0.5)

    def test_explicit_standard_or_daylight_must_match_the_date(self) -> None:
        """EST in November and EDT in June convert; the mismatched ones need review.

        Sources often write "EST" all year, so "EST" in June could mean either
        offset. The student checks those.
        """
        self.assert_due("Lab 1 due Nov 29, 2026 at 5 PM EST", "2026-11-29T17:00")
        self.assert_due("Lab 1 due Jun 29, 2026 at 5 PM EDT", "2026-06-29T17:00")
        self.assert_due(
            "Lab 1 due Nov 29, 2026 at 5 PM Pacific Standard Time", "2026-11-29T20:00"
        )
        self.assert_review("Lab 1 due Jun 29, 2026 at 5 PM EST")
        self.assert_review("Lab 1 due Nov 29, 2026 at 5 PM EDT")
        self.assert_review("Lab 1 due Jun 29, 2026 at 5 PM Pacific Standard Time")

    def test_skipped_or_repeated_hours_need_review(self) -> None:
        """A source time in a DST gap, or a result in a repeated hour, needs review."""
        # 2:30 AM on March 8, 2026 does not exist in New York.
        self.assert_review("Lab 1 due Mar 8, 2026 at 2:30 AM ET")
        # 5:30 AM UTC on November 1, 2026 is 1:30 AM in New York, which happens twice.
        self.assert_review("Lab 1 due Nov 1, 2026 at 5:30 AM UTC")
        # 6:30 AM UTC is the second 1:30 AM in New York that morning.
        self.assert_review("Lab 1 due Nov 1, 2026 at 6:30 AM UTC")

    def test_without_a_workspace_zone_the_old_review_note_stays(self) -> None:
        """Callers that do not know the workspace zone still get a review note."""
        self.assert_review("Lab 1 due Nov 29, 2026 at 5 PM ET", timezone=None)

    def test_unknown_workspace_zone_is_rejected(self) -> None:
        """An invalid IANA name is an input error, not a silent fallback."""
        with self.assertRaises(DocumentError):
            extract(
                ["Lab 1 due Nov 29, 2026 at 5 PM ET"], "Paste", timezone="Mars/Base"
            )


class EffortTests(unittest.TestCase):
    """Effort estimates stated in the source pre-fill ``minutes``."""

    def assert_minutes(self, text: str, minutes: int | None) -> None:
        """Assert the single candidate in ``text`` has ``minutes``."""
        with self.subTest(text=text):
            row = one(text)
            self.assertEqual(row["minutes"], minutes)
            if minutes is None:
                self.assertNotIn(NOTE_EFFORT, row["note"])
            else:
                self.assertIn(NOTE_EFFORT, row["note"])

    def test_stated_estimates(self) -> None:
        """Common ways of stating effort, including across a line break."""
        due = "Lab 1 due Nov 29, 2026 at 5 PM. "
        self.assert_minutes(due + "Expect\nabout 4 hours.", 240)
        self.assert_minutes(due + "~3 hrs", 180)
        self.assert_minutes(due + "Estimated time: 90 minutes.", 90)
        self.assert_minutes(due + "It should take 2-3 hours.", 180)
        self.assert_minutes(due + "Expect 1.5 hours of work.", 90)
        self.assert_minutes(due + "Plan for about 45 min.", 45)
        self.assert_minutes(due + "Time estimate: 2 to 4 hours", 240)

    def test_durations_that_are_not_estimates(self) -> None:
        """Grace periods, lead times and class times are not effort."""
        due = "Lab 1 due Nov 29, 2026 at 5 PM. "
        self.assert_minutes(due + "Late work is accepted within 48 hours.", None)
        self.assert_minutes(due + "Submit 30 minutes before your section.", None)
        self.assert_minutes(due + "Lectures run 75 minutes.", None)
        self.assert_minutes(due + "The exam takes place in Mudd 833.", None)

    def test_conflicting_or_implausible_estimates_are_left_blank(self) -> None:
        """Two different estimates, zero, or more than two weeks of work."""
        due = "Lab 1 due Nov 29, 2026 at 5 PM. "
        self.assert_minutes(due + "Expect 2 hours. Part B should take 5 hours.", None)
        self.assert_minutes(due + "Expect about 0 hours.", None)
        self.assert_minutes(due + "Expect about 400 hours.", None)

    def test_enormous_numbers_do_not_break_the_parse(self) -> None:
        """A number too large for a float is left blank, not an error."""
        self.assert_minutes(
            "Lab 1 due Nov 29, 2026 at 5 PM. Expect " + "9" * 400 + " hours.", None
        )

    def test_repeated_identical_estimates_count_once(self) -> None:
        """Saying the same estimate twice is not a conflict."""
        self.assert_minutes(
            "Lab 1 due Nov 29, 2026 at 5 PM. Expect 2 hours. (Expect 2 hours.)", 120
        )


class ParseApiTests(unittest.TestCase):
    """The parse endpoints accept the workspace zone."""

    def setUp(self) -> None:
        """Use a temporary database."""
        use_inline_sandbox(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = str(Path(folder.name) / "intake.db")
        environment = patch.dict(os.environ, {"DEADLINE_DB": database})
        environment.start()
        self.addCleanup(environment.stop)
        self.client = TestClient(app)

    def test_pasted_text_with_a_zone(self) -> None:
        """``POST /parse/text`` converts using the body's ``timezone``."""
        res = self.client.post(
            "/api/intake/parse/text",
            json={
                "text": "Lab 1 due Nov 29, 2026 at 5 PM ET",
                "timezone": "America/Chicago",
            },
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()[0]["due"], "2026-11-29T16:00")

    def test_pdf_with_a_zone(self) -> None:
        """``POST /parse/pdf`` converts using the form's ``timezone``."""
        res = self.client.post(
            "/api/intake/parse/pdf",
            files={"file": ("syllabus.pdf", render(SYLLABUS))},
            data={"timezone": NEW_YORK},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.assertEqual(res.status_code, 200)
        rows = res.json()
        self.assertEqual(
            [r["due"] for r in rows][:2], ["2026-12-03T23:59", "2026-12-04T17:00"]
        )
        self.assertEqual(rows[0]["minutes"], 240)

    def test_without_a_zone_the_endpoints_keep_the_review_note(self) -> None:
        """Older clients that send no zone see the previous behaviour."""
        res = self.client.post(
            "/api/intake/parse/text",
            json={"text": "Lab 1 due Nov 29, 2026 at 5 PM ET"},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.assertEqual(res.json()[0]["note"], NOTE_ZONED)

    def test_invalid_zone_is_a_422(self) -> None:
        """An unknown zone name is rejected with a readable message."""
        res = self.client.post(
            "/api/intake/parse/text",
            json={"text": "Lab 1 due Nov 29, 2026 at 5 PM ET", "timezone": "Mars/Base"},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.assertEqual(res.status_code, 422)

    def test_invalid_zone_on_a_pdf_is_a_422_before_parsing(self) -> None:
        """The form's zone is checked before the PDF is read."""
        res = self.client.post(
            "/api/intake/parse/pdf",
            files={"file": ("syllabus.pdf", b"not a pdf")},
            data={"timezone": "Mars/Base"},
            headers={"X-Requested-With": "deadline-rescue"},
        )
        self.assertEqual(res.status_code, 422)
        self.assertIn("IANA", res.json()["detail"])
