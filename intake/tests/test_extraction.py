"""Regression tests for deadline, course and title extraction edge cases.

Each case pins a parsing bug found in review: 12-hour clock spellings, bare
clock times without AM/PM, time-before-date phrasing, named time zones, room
numbers mistaken for course codes, headings used as titles and mid-line due
cues that start spurious candidates.
"""

import unittest

from intake.documents import (
    NOTE_MERIDIEM,
    NOTE_MIDNIGHT,
    NOTE_ZONED,
    Candidate,
    extract,
)


def one(text: str) -> Candidate:
    """Extract exactly one candidate from ``text``."""
    rows = extract([text], "Paste")
    if len(rows) != 1:
        raise AssertionError(f"expected one candidate, got {rows!r}")
    return rows[0]


class ClockTests(unittest.TestCase):
    """Clock spellings after or before the date."""

    def assert_due(self, line: str, due: str) -> None:
        """Assert that ``line`` pre-fills ``due``."""
        with self.subTest(line=line):
            self.assertEqual(one(line)["due"], due)

    def assert_review(self, line: str, note: str) -> None:
        """Assert that ``line`` leaves ``due`` blank with ``note``."""
        with self.subTest(line=line):
            row = one(line)
            self.assertEqual((row["due"], row["note"]), ("", note))
            self.assertTrue(row["needs_date_review"])

    def test_dotted_and_compact_meridiem(self) -> None:
        """``p.m.``, ``P.M.``, ``pm`` and ``a.m.`` all keep their half of day."""
        for spelling in ("p.m.", "P.M.", "pm", "PM", "p.m", "p. m."):
            self.assert_due(
                f"Lab 1 due Nov 29, 2026 at 11:59 {spelling}", "2026-11-29T23:59"
            )
        self.assert_due("Lab 1 due Nov 29, 2026 at 11:59pm", "2026-11-29T23:59")
        self.assert_due("Lab 1 due Nov 29, 2026 at 9:15 a.m.", "2026-11-29T09:15")
        self.assert_due("Lab 1 due Nov 29, 2026 at 12:30 AM", "2026-11-29T00:30")
        self.assert_due("Lab 1 due Nov 29, 2026 at 12 PM", "2026-11-29T12:00")

    def test_bare_twelve_hour_clock_needs_meridiem(self) -> None:
        """``at 5:00`` could be 05:00 or 17:00, so it is left for review."""
        self.assert_review("Lab 1 due Nov 29, 2026 at 5:00", NOTE_MERIDIEM)
        self.assert_review("Lab 1 due December 3, 2026 at 12:30", NOTE_MERIDIEM)
        self.assertIn("AM or PM", NOTE_MERIDIEM)

    def test_unambiguous_twenty_four_hour_clock(self) -> None:
        """Hours from 13, leading zeros and ISO dates read as 24-hour time."""
        self.assert_due("Lab 1 due Nov 29, 2026 at 17:00", "2026-11-29T17:00")
        self.assert_due("Lab 1 due Nov 29, 2026 at 09:00", "2026-11-29T09:00")
        self.assert_due("Lab 1 due Nov 29, 2026 00:30", "2026-11-29T00:30")
        self.assert_due("Lab 1 due 2026-11-29 10:10", "2026-11-29T10:10")
        self.assert_due("Lab 1 due 2026-11-29T12:30", "2026-11-29T12:30")

    def test_invalid_clock_values_are_not_prefilled(self) -> None:
        """Out-of-range clock values never become deadlines."""
        for line in (
            "Lab 1 due Nov 29, 2026 at 13 PM",
            "Lab 1 due Nov 29, 2026 at 0 AM",
            "Lab 1 due Nov 29, 2026 at 24:30",
            "Lab 1 due Nov 29, 2026 at 5 noon",
        ):
            with self.subTest(line=line):
                self.assertEqual(one(line)["due"], "")

    def test_by_connector_and_noon(self) -> None:
        """``by 11:59pm``, ``at noon`` and ``12:00 noon`` are recognized."""
        self.assert_due("Lab 1 due Nov 29, 2026 by 11:59pm", "2026-11-29T23:59")
        self.assert_due("Lab 1 due Dec 4, 2026 at noon", "2026-12-04T12:00")
        self.assert_due("Lab 1 due Dec 3, 2026 12:00 noon", "2026-12-03T12:00")
        self.assert_due(
            "Lab 1 due Friday, December 4, 2026 by 5 pm", "2026-12-04T17:00"
        )

    def test_midnight_is_left_for_review(self) -> None:
        """``midnight`` could mean the start or end of the day."""
        self.assert_review("Lab 1 due Nov 29, 2026 at midnight", NOTE_MIDNIGHT)

    def test_twelve_am_is_midnight_and_left_for_review(self) -> None:
        """``12 AM`` is midnight, with the same start-or-end-of-day ambiguity."""
        for spelling in ("12 AM", "12:00 a.m.", "12am", "12:00 AM"):
            with self.subTest(spelling):
                self.assert_review(
                    f"Lab 1 due Nov 29, 2026 at {spelling}", NOTE_MIDNIGHT
                )
        self.assert_review("Lab 1 due 12 AM on Nov 29, 2026", NOTE_MIDNIGHT)

    def test_time_before_date(self) -> None:
        """``11:59 PM on Nov 29, 2026`` and ``by noon on ...`` are recognized."""
        self.assert_due("Lab 1 due 11:59 PM on Nov 29, 2026", "2026-11-29T23:59")
        self.assert_due(
            "Homework 4 due by 11:59 p.m. on Monday, November 30, 2026.",
            "2026-11-30T23:59",
        )
        self.assert_due("Lab 1 due by noon on November 24, 2026", "2026-11-24T12:00")
        self.assert_review("Lab 1 due 5:00 on Nov 29, 2026", NOTE_MERIDIEM)

    def test_named_and_parenthesized_zones(self) -> None:
        """Zone names and abbreviations, with or without parentheses, flag review."""
        for suffix in (
            "(ET)",
            "ET",
            "EST",
            "Eastern",
            "Eastern Time",
            "Pacific Standard Time",
            "(Central)",
            "PT",
            "UTC",
            "+05:30",
        ):
            self.assert_review(f"Lab 1 due Nov 29, 2026 at 5 PM {suffix}", NOTE_ZONED)
        self.assert_review("Lab 1 due 11:59 PM ET on Nov 29, 2026", NOTE_ZONED)
        self.assert_review("Lab 1 due 11:59 PM on Nov 29, 2026 (ET)", NOTE_ZONED)

    def test_zone_after_a_comma(self) -> None:
        """``11:59 PM, Eastern`` names a zone as much as ``11:59 PM Eastern``."""
        self.assert_review("Lab 1 due Nov 29, 2026, 11:59 PM, Eastern", NOTE_ZONED)
        self.assert_review("Lab 1 due Nov 29, 2026 at 5 PM, ET", NOTE_ZONED)
        self.assert_review("Lab 1 due 11:59 PM, ET, on Nov 29, 2026", NOTE_ZONED)

    def test_words_after_time_are_not_zones(self) -> None:
        """Ordinary words after the time do not look like a time zone."""
        self.assert_due(
            "Lab 1 due Nov 29, 2026 at 5 PM at the front desk", "2026-11-29T17:00"
        )

    def test_time_ranges_are_not_deadlines(self) -> None:
        """``1:10-4:00 PM`` starts with an AM/PM-less time."""
        self.assertEqual(one("Final exam: December 14, 2026, 1:10-4:00 PM")["due"], "")


class StructureTests(unittest.TestCase):
    """Course, title and candidate boundaries."""

    def test_room_numbers_and_standards_do_not_switch_course(self) -> None:
        """Codes mid-line (rooms, standards) are not course headings."""
        rows = extract(
            [
                "ECON UN3211 Intermediate Microeconomics\n"
                "Office hours in CSB 451. Dates use ISO 8601.\n"
                "TA office hours move to Room ECON 1102 on December 1, 2026.\n"
                "Problem Set 6 due Nov 25, 2026 at 5 PM"
            ],
            "Paste",
        )
        self.assertEqual(
            [(r["course"], r["title"]) for r in rows],
            [("ECON UN3211", "Problem Set 6")],
        )

    def test_course_code_lines_still_set_the_course(self) -> None:
        """A code at the start of a line still sets the course for later lines."""
        rows = extract(
            ["COMS W4111\nLab 1 due Friday\nHIST UN2001 Essay due Friday"], "Paste"
        )
        self.assertEqual(
            [(r["course"], r["title"]) for r in rows],
            [("COMS W4111", "Lab 1"), ("HIST UN2001", "Essay")],
        )

    def test_heading_is_not_a_title(self) -> None:
        """A bare due line right after ``Course:`` does not borrow the heading."""
        row = one("Course: Data Science\nDue Dec 1, 2026 at 9 AM")
        self.assertEqual(row["course"], "Data Science")
        self.assertEqual(row["title"], "")
        self.assertEqual(row["due"], "2026-12-01T09:00")
        row = one("COMS W4111 Databases\nDue Dec 1, 2026 at 9 AM")
        self.assertEqual((row["course"], row["title"]), ("COMS W4111", ""))

    def test_policy_sentences_do_not_start_candidates(self) -> None:
        """Mid-line due cues need a date or an assignment noun."""
        rows = extract(
            [
                "Late work is due within 48 hours for half credit.\n"
                "Regrade requests are due within one week.\n"
                "Peer feedback letters are due 11:59 PM on Dec 6, 2026."
            ],
            "Paste",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["due"], "2026-12-06T23:59")

    def test_relative_due_cue_still_starts_a_candidate(self) -> None:
        """``Checkpoint due next Friday`` is kept and flagged for review."""
        for text in (
            "Course: CHEM 101\nCheckpoint due next Friday",
            "Checkpoint due tomorrow",
            "Checkpoint is due on Thursday.",
        ):
            with self.subTest(text=text):
                row = one(text)
                self.assertEqual(row["title"].split()[0], "Checkpoint")
                self.assertTrue(row["needs_date_review"])
        self.assertEqual(extract(["Papers are due every other Friday."], "P"), [])


if __name__ == "__main__":
    unittest.main()
