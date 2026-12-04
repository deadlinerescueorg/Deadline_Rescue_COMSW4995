"""Year suggestions for deadlines written without a year (``intake.suggest``).

``suggested_due`` is separate from ``due``: these tests pin the year rule
(term, nearest document date, upload date, else nothing) and that ``due`` and
``needs_date_review`` never change.
"""

import json
import unittest
from collections.abc import Sequence
from datetime import date
from unittest.mock import patch

from agent.llm import Message, ModelReply
from intake.assisted import read_document
from intake.documents import Candidate
from intake.suggest import add_suggestions, suggest

TODAY = date(2026, 12, 4)


def pick(excerpt: str, text: str = "", today: date | None = None) -> str:
    """Return only the suggestion for ``excerpt`` (``""`` when there is none)."""
    result = suggest(excerpt, text or excerpt, today, None)
    return result[0] if result else ""


def draft(due: str) -> Candidate:
    """A minimal draft of "Due Nov 29" with the given ``due``."""
    return {
        "id": "d",
        "title": "Project",
        "course": "",
        "due": due,
        "suggested_due": "",
        "minutes": None,
        "priority": "normal",
        "source": "x",
        "page": 1,
        "excerpt": "Due Nov 29",
        "note": "Enter it.",
        "needs_date_review": not due,
        "reader": "built-in",
    }


class TermTests(unittest.TestCase):
    """The document's term decides first."""

    def test_fall_covers_august_to_december_in_the_term_year(self) -> None:
        """A fall term puts "Nov 29" in the term year, whatever today is."""
        text = "Fall 2026 syllabus\nProject due Nov 29"
        found = pick("Project due Nov 29", text, date(2030, 1, 1))
        self.assertEqual(found, "2026-11-29")

    def test_january_after_a_fall_term_is_next_year(self) -> None:
        """Dec to Jan rollover inside a fall term."""
        text = "Autumn 2026\nFinal due Jan 12"
        self.assertEqual(pick("Final due Jan 12", text), "2027-01-12")

    def test_spring_and_summer_use_the_term_year(self) -> None:
        """Spring is Jan to May and summer May to Aug in the term year."""
        spring = pick("Quiz due Feb 6", "Spring 2027\nQuiz due Feb 6")
        summer = pick("Quiz due Jul 6", "2028 Summer\nQuiz due Jul 6")
        self.assertEqual((spring, summer), ("2027-02-06", "2028-07-06"))

    def test_a_month_outside_the_term_falls_through(self) -> None:
        """A July date in a fall term uses the upload date instead."""
        text = "Fall 2026\nQuiz due Jul 6"
        self.assertEqual(pick("Quiz due Jul 6", text, date(2027, 6, 1)), "2027-07-06")

    def test_two_different_terms_give_no_term_signal(self) -> None:
        """Fall 2026 and Spring 2027 together are ambiguous."""
        text = "Fall 2026 and Spring 2027\nQuiz due Nov 29"
        self.assertEqual(pick("Quiz due Nov 29", text, date(2025, 11, 1)), "2025-11-29")


class NearbyDateTests(unittest.TestCase):
    """Without a term, the nearest full date in the document wins."""

    def test_december_to_january_rollover(self) -> None:
        """Jan 8 beside "Dec 15, 2026" is in 2027."""
        text = "Midterm due Dec 15, 2026\nPaper due Jan 8"
        self.assertEqual(pick("Paper due Jan 8", text), "2027-01-08")

    def test_explicit_document_dates_beat_the_upload_date(self) -> None:
        """Conflicting signals: the document says 2025, today says 2026."""
        text = "Lab due Mar 3, 2025\nReport due Mar 17"
        self.assertEqual(pick("Report due Mar 17", text, TODAY), "2025-03-17")


class UploadDateTests(unittest.TestCase):
    """The upload date is the last resort, and no signal means no suggestion."""

    def test_the_year_nearest_the_upload_date(self) -> None:
        """Early January uploaded in December means the coming January."""
        self.assertEqual(pick("Due Jan 9", today=TODAY), "2027-01-09")
        self.assertEqual(pick("Due Nov 29", today=TODAY), "2026-11-29")

    def test_no_signal_means_no_suggestion(self) -> None:
        """No term, no other dates, no upload date."""
        self.assertEqual(pick("Due Nov 29"), "")

    def test_an_impossible_date_gets_no_suggestion(self) -> None:
        """Feb 30 exists in no year."""
        self.assertEqual(pick("Due Feb 30", today=TODAY), "")


class ShapeTests(unittest.TestCase):
    """Datetime when the time is clear, else a date; numeric and notes."""

    def test_a_clear_time_gives_a_datetime(self) -> None:
        """A time of 5 PM suggests the full datetime."""
        self.assertEqual(pick("Due Nov 29 at 5 PM", today=TODAY), "2026-11-29T17:00")

    def test_an_unclear_time_gives_a_date(self) -> None:
        """A bare "5:00" could be morning or evening."""
        self.assertEqual(pick("Due Nov 29 at 5:00", today=TODAY), "2026-11-29")

    def test_numeric_week_of(self) -> None:
        """A "Week of 12/3" is read as month/day and says so."""
        result = suggest("Week of 12/3", "Week of 12/3", TODAY, None)
        self.assertIsNotNone(result)
        suggestion, note = result or ("", "")
        self.assertEqual(suggestion, "2026-12-03")
        self.assertIn("month/day", note)

    def test_a_full_date_or_two_dates_get_no_suggestion(self) -> None:
        """Only a lone yearless date is suggested."""
        self.assertEqual(pick("Due Nov 29, 2026", today=TODAY), "")
        self.assertEqual(pick("Due Nov 29 or Dec 1", today=TODAY), "")

    def test_drafts_with_a_due_are_left_alone(self) -> None:
        """``due`` and ``needs_date_review`` are never changed."""
        undated, dated = draft(""), draft("2026-11-29T17:00")
        add_suggestions([undated, dated], ["Due Nov 29"], TODAY, None)
        self.assertEqual(undated["due"], "")
        self.assertTrue(undated["needs_date_review"])
        self.assertEqual(undated["suggested_due"], "2026-11-29")
        self.assertTrue(undated["note"].startswith("Enter it. "))
        self.assertEqual(dated["suggested_due"], "")
        self.assertEqual(dated["note"], "Enter it.")


class FakeModel:
    """A chat model that proposes "Project 2" from the document."""

    name = "fake"

    def __init__(
        self, quote: str = "Project 2 due Nov 29", due: str = "Nov 29"
    ) -> None:
        """Propose one item quoting ``quote`` with the due phrase ``due``."""
        self.item = {
            "title": "Project 2",
            "course": "",
            "due_text": due,
            "source_quote": quote,
        }
        self.calls: list[tuple[Sequence[Message], Sequence[Message]]] = []

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Record the call and return one grounded item."""
        self.calls.append((messages, tools))
        return ModelReply(content=json.dumps({"items": [self.item]}))


@patch("intake.assisted.upload_date", new=lambda: TODAY)
class ReaderTests(unittest.TestCase):
    """Both readers report suggestions through ``read_document``."""

    DOC = "Fall 2026\nProject 2 due Nov 29\n"

    def test_the_rules_reader(self) -> None:
        """Built-in drafts get ``suggested_due`` and keep an empty ``due``."""
        reading = read_document([self.DOC], "x", None, None)
        [found] = reading.candidates
        self.assertEqual(found["due"], "")
        self.assertTrue(found["needs_date_review"])
        self.assertEqual(found["suggested_due"], "2026-11-29")

    def test_the_grounded_path(self) -> None:
        """Assistant drafts get the same suggestion."""
        reading = read_document([self.DOC], "x", None, FakeModel())
        [found] = reading.candidates
        self.assertEqual(found["reader"], "assistant")
        self.assertEqual(found["due"], "")
        self.assertTrue(found["needs_date_review"])
        self.assertEqual(found["suggested_due"], "2026-11-29")
        self.assertIn("Fall 2026 term", found["note"])

    def test_a_grounded_suggestion_ignores_other_dates_in_the_quote(self) -> None:
        """The due phrase "Friday" has no date, so Nov 29 is not offered."""
        doc = "Fall 2026\nOn Nov 29 we start; Project 2 due Friday\n"
        model = FakeModel("On Nov 29 we start; Project 2 due Friday", "Friday")
        [found] = read_document([doc], "x", None, model).candidates
        self.assertEqual((found["due"], found["suggested_due"]), ("", ""))

    def test_a_grounded_suggestion_keeps_a_zone_after_the_phrase(self) -> None:
        """A quote that stops before "PST" still converts the zoned time."""
        doc = "Fall 2026\nProject 2 due Nov 29 at 11:59 PM PST\n"
        model = FakeModel("Project 2 due Nov 29 at 11:59 PM", "Nov 29 at 11:59 PM")
        reading = read_document([doc], "x", "America/New_York", model)
        [found] = reading.candidates
        self.assertEqual(found["suggested_due"], "2026-11-30T02:59")


if __name__ == "__main__":
    unittest.main()
