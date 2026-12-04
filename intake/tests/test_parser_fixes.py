"""Regression tests for zone case, course headings, truncation and date forms.

All text here is invented; none of it is drawn from the evaluation corpus.
"""

import unittest

from intake.documents import (
    MAX_CANDIDATES,
    NOTE_SHORT_YEAR,
    NOTE_TRUNCATED,
    NOTE_VERIFY,
    Candidate,
    extract,
)

CHICAGO = "America/Chicago"


def rows(text: str, timezone: str | None = CHICAGO) -> list[Candidate]:
    """Extract candidates from pasted ``text``."""
    return extract([text], "Paste", timezone=timezone)


class ZoneCaseTests(unittest.TestCase):
    """Abbreviations are case-sensitive; spelled-out zone names are not."""

    def test_et_al_is_not_a_time_zone(self) -> None:
        """The Latin "et al." after a time is not Eastern Time."""
        found = rows("Homework 1 due Nov 29, 2026 at 5 PM et al.")
        self.assertEqual(
            [(row["due"], row["note"]) for row in found],
            [("2026-11-29T17:00", NOTE_VERIFY)],
        )

    def test_lowercase_abbreviations_in_other_positions(self) -> None:
        """Lowercase ``utc``, ``est`` and ``z`` do not name a zone either."""
        for zone in ("utc", "est", "gmt", "ct", "z"):
            with self.subTest(zone=zone):
                found = rows(f"Homework 1 due Nov 29, 2026 at 5 PM {zone}")
                self.assertEqual(found[0]["due"], "2026-11-29T17:00")
        # Before the date a stray "et" leaves the time unreadable: left blank
        # for review, but never converted as Eastern.
        found = rows("Homework 1 due at 5 pm et on Nov 29, 2026")
        self.assertNotIn("Converted", found[0]["note"])

    def test_uppercase_abbreviations_still_convert(self) -> None:
        """``ET`` still converts to the workspace zone."""
        found = rows("Homework 1 due Nov 29, 2026 at 5 PM ET")
        self.assertEqual(found[0]["due"], "2026-11-29T16:00")
        self.assertTrue(found[0]["note"].startswith("Converted from ET"))

    def test_spelled_out_names_ignore_case(self) -> None:
        """Eastern time in lowercase and PACIFIC TIME in capitals still convert."""
        low = rows("Homework 1 due Nov 29, 2026 at 5 PM eastern time")
        self.assertEqual(low[0]["due"], "2026-11-29T16:00")
        high = rows("Homework 1 due Nov 29, 2026 at 5 PM PACIFIC TIME")
        self.assertEqual(high[0]["due"], "2026-11-29T19:00")


class CourseDenyTests(unittest.TestCase):
    """Calendar and layout words are not department codes."""

    def test_season_and_total_lines_do_not_relabel_assignments(self) -> None:
        """Season and total lines keep the earlier course."""
        text = (
            "COMS W4111 Databases\n"
            "FALL 2026\n"
            "Homework 1 due Nov 29, 2026 at 5 PM\n"
            "TOTAL 1000\n"
            "Homework 2 due Dec 6, 2026 at 5 PM\n"
        )
        self.assertEqual([r["course"] for r in rows(text)], ["COMS W4111"] * 2)

    def test_deny_words_never_become_the_first_course(self) -> None:
        """With no real course heading the course stays empty."""
        for word in ("FALL", "SPRING", "NOV", "TOTAL", "ROOM", "PAGE", "WEEK", "UNIT"):
            with self.subTest(word=word):
                text = f"{word} 2026\nHomework 1 due Nov 29, 2026 at 5 PM\n"
                self.assertEqual([r["course"] for r in rows(text)], [""])

    def test_deny_words_glued_to_digits_are_refused(self) -> None:
        """Deny words glued to their digits (FALL2026, TOTAL1000) are refused."""
        for word in ("FALL2026", "TOTAL1000"):
            with self.subTest(word=word):
                text = f"{word}\nHomework 1 due Nov 29, 2026 at 5 PM\n"
                self.assertEqual([r["course"] for r in rows(text)], [""])

    def test_real_codes_still_set_the_course(self) -> None:
        """Genuine codes are unaffected by the deny-set."""
        text = "HIST UN2001\nEssay 1 due Nov 29, 2026 at 5 PM\n"
        self.assertEqual(rows(text)[0]["course"], "HIST UN2001")


class TruncationTests(unittest.TestCase):
    """More than 100 candidates return the first 100 and say so."""

    @staticmethod
    def many(count: int) -> str:
        """Return ``count`` dated homework lines."""
        return "\n".join(
            f"Homework {n} due Nov 29, 2026 at 5 PM" for n in range(1, count + 1)
        )

    def test_extra_candidates_are_dropped_with_a_note(self) -> None:
        """The first 100 come back and the list's ends carry the notice."""
        found = rows(self.many(MAX_CANDIDATES + 5))
        self.assertEqual(len(found), MAX_CANDIDATES)
        self.assertEqual(found[0]["title"], "Homework 1")
        self.assertEqual(found[-1]["title"], f"Homework {MAX_CANDIDATES}")
        self.assertIn(NOTE_TRUNCATED, found[0]["note"])
        self.assertIn(NOTE_TRUNCATED, found[-1]["note"])
        self.assertNotIn(NOTE_TRUNCATED, found[1]["note"])

    def test_exactly_the_limit_has_no_notice(self) -> None:
        """A full 100 that lost nothing is not flagged."""
        found = rows(self.many(MAX_CANDIDATES))
        self.assertEqual(len(found), MAX_CANDIDATES)
        self.assertTrue(all(NOTE_TRUNCATED not in r["note"] for r in found))


class DateFormTests(unittest.TestCase):
    """Day-before-month dates parse; two-digit years explain themselves."""

    def test_day_month_name_year(self) -> None:
        """Day-first dates with a month name give a deadline."""
        for date in ("29 November 2026", "29th Nov 2026", "29 Nov, 2026"):
            with self.subTest(date=date):
                found = rows(f"Homework 1 due {date} at 5 PM")
                self.assertEqual(found[0]["due"], "2026-11-29T17:00")

    def test_leading_number_does_not_swallow_a_month_day(self) -> None:
        """A number before a month-day date is not read as a day-first date."""
        found = rows("Lab 3 due Mar 12, 2027 at 5 PM")
        self.assertEqual(found[0]["due"], "2027-03-12T17:00")

    def test_day_first_date_cannot_span_a_line_break(self) -> None:
        """An assignment number at a line end is not the day of the next line."""
        found = rows("Lab 3\nNov 2026 at 5 PM")
        self.assertTrue(all(r["due"] == "" for r in found))

    def test_two_digit_year_gets_a_clear_note(self) -> None:
        """A two-digit year is left blank with a note naming the problem."""
        found = rows("Homework 1 due 11/29/26 at 5 PM")
        self.assertEqual((found[0]["due"], found[0]["note"]), ("", NOTE_SHORT_YEAR))
        self.assertTrue(found[0]["needs_date_review"])


if __name__ == "__main__":
    unittest.main()
