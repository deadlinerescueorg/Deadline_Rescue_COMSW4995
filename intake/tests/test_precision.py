"""Precision rules derived from the ``real_dev`` spurious drafts.

After the layout fixes, ``real_dev`` still produced drafts the gold labels do
not count: section headings, policy sentences, administrative deadlines,
recurring-time rules and a word-count line used as a title. Each test below
uses invented text with the same shape and states the rule it protects. The
rules were chosen from ``real_dev`` only; the ``real_heldout`` split was not
read while writing them.
"""

import unittest

from intake.documents import Candidate, extract


def drafts(text: str) -> list[Candidate]:
    """Extract candidates from one pasted page."""
    return extract([text], "Paste")


def titles(text: str) -> list[str]:
    """Return the candidate titles of one pasted page."""
    return [row["title"] for row in drafts(text)]


class AdministrativeDeadlineTests(unittest.TestCase):
    """Add, drop and withdrawal deadlines are registrar dates, not work."""

    def test_add_deadline_row_is_not_an_assignment(self) -> None:
        """A lab-session row whose note is ``add deadline`` is skipped."""
        text = (
            "| LAB 4 | Jan 30 2026 | pointers | add deadline\n"
            "| 5 | Feb 3 2026 | arrays | Homework 1 due 11:59 pm"
        )
        self.assertEqual(titles(text), ["Homework 1"])

    def test_drop_and_withdrawal_deadlines_are_skipped(self) -> None:
        """``Last day to drop`` style deadlines never become drafts."""
        self.assertEqual(titles("Project drop deadline: Feb 9, 2026"), [])
        self.assertEqual(titles("Course withdrawal deadline Mar 20, 2026"), [])

    def test_an_assignment_deadline_is_still_drafted(self) -> None:
        """The word ``deadline`` alone still marks real work."""
        self.assertEqual(titles("Project deadline: Feb 9, 2026"), ["Project"])


class AdministrativeCellTests(unittest.TestCase):
    """An administrative entry in one cell does not hide its neighbours."""

    def test_work_beside_a_drop_deadline_in_a_header_table(self) -> None:
        """``Homework 1; drop deadline`` lists Homework 1 only."""
        text = "Assessment | Due date\nHomework 1; drop deadline | Feb 3, 2026 5 PM"
        self.assertEqual(titles(text), ["Homework 1"])


class SentenceTests(unittest.TestCase):
    """A sentence that merely mentions work does not name an assignment."""

    def test_descriptive_sentences_are_not_drafted(self) -> None:
        """``X are Y`` and ``X can be Y`` sentences are prose."""
        self.assertEqual(
            titles("Essays are short pieces of writing. You are welcome to revise."),
            [],
        )
        self.assertEqual(
            titles("Lab notebooks can be revised and resubmitted for a regrade."), []
        )

    def test_future_tense_description_with_unspecified_dates(self) -> None:
        """A parenthesis that only promises due dates is not a dated cue."""
        text = "The project will consist of four parts (due dates set in week two):"
        self.assertEqual(titles(text), [])

    def test_a_dated_sentence_is_still_an_assignment(self) -> None:
        """A due date after the cue keeps ``Quiz 3 is due ...`` a candidate."""
        rows = drafts("Quiz 3 is due Nov 4, 2026 at 5 PM")
        self.assertEqual([r["title"] for r in rows], ["Quiz 3"])
        self.assertEqual(rows[0]["due"], "2026-11-04T17:00")

    def test_dated_statements_and_dated_cues_stay_candidates(self) -> None:
        """A date in the sentence, or after its due cue, makes it an assignment."""
        self.assertEqual(len(drafts("Quiz 3 will be held on Oct 5, 2026")), 1)
        self.assertEqual(len(drafts("Essay 2 will be graded, due Oct 5, 2026")), 1)

    def test_a_verb_in_a_subtitle_does_not_make_a_sentence(self) -> None:
        """A verb after a colon belongs to the subtitle, so the essay is kept."""
        self.assertEqual(titles("Essay 2: What are human rights?"), ["Essay 2"])


class HeadingTests(unittest.TestCase):
    """A bare section heading is not an assignment."""

    def test_heading_without_number_date_or_cue_is_dropped(self) -> None:
        """``Final Project`` followed by unrelated prose has nothing to review."""
        self.assertEqual(titles("Final Project\nGrading is described below."), [])
        self.assertEqual(titles("Weekly Homework"), [])

    def test_numbered_work_without_a_date_is_kept_for_review(self) -> None:
        """``Homework 3`` names one assignment, so the student is asked."""
        self.assertEqual(titles("Homework 3"), ["Homework 3"])

    def test_name_followed_by_a_time_line_is_kept(self) -> None:
        """``Homework: Final Project`` above ``(5:00pm)`` is an assignment."""
        self.assertEqual(
            titles("Due\nHomework: Final Project\n(5:00pm)"),
            ["Homework: Final Project"],
        )

    def test_heading_followed_by_a_weekday_date_is_kept(self) -> None:
        """A line that opens with a weekday and a date dates the heading."""
        self.assertEqual(
            titles("Final Project\nFriday, November 6, 2026 at 5 PM"), ["Final Project"]
        )

    def test_heading_followed_by_a_due_line_is_kept(self) -> None:
        """A name above ``Due Friday, Nov 6`` is an assignment."""
        self.assertEqual(titles("Final Project\nDue Friday, Nov 6"), ["Final Project"])


class RecurringRuleTests(unittest.TestCase):
    """A time relative to a meeting is a rule, not one assignment."""

    def test_time_on_the_lab_day_is_not_a_draft(self) -> None:
        """``by 1:00 PM that lab day`` repeats every week."""
        self.assertEqual(
            titles("Pre-Lab: Submitted via the portal by 1:00 PM that lab day:"), []
        )
        self.assertEqual(
            titles("Post-Lab: Submitted by 1:00 PM on the following lab day:"), []
        )

    def test_a_dated_lab_report_is_still_drafted(self) -> None:
        """A calendar date makes it one assignment."""
        self.assertEqual(
            titles("Lab 2 report due 1:00 PM Friday, Nov 6, 2026"), ["Lab 2 report"]
        )

    def test_a_later_line_about_the_next_class_day_does_not_drop_the_work(self) -> None:
        """Only the line that names the work can make it a recurring rule."""
        rows = drafts(
            "Lab 2 report due next Friday\nSubmit it on the following class day."
        )
        self.assertEqual([r["title"] for r in rows], ["Lab 2 report"])


class LengthLineTests(unittest.TestCase):
    """A word-count line is a requirement, not the assignment's name."""

    def test_length_line_above_due_is_skipped_for_the_title(self) -> None:
        """The name two lines above ``Due ...`` is used instead."""
        text = (
            "Annotated bibliography\n"
            "1,500-2,000 words, excluding references\n"
            "Due Wednesday, February 7, 2029 by 5:00 pm"
        )
        rows = drafts(text)
        self.assertEqual([r["title"] for r in rows], ["Annotated bibliography"])
        self.assertEqual(rows[0]["due"], "2029-02-07T17:00")


class NumberedLabelTests(unittest.TestCase):
    """A numbered label followed by a sentence is titled by the label."""

    def test_short_imperative_description_is_not_part_of_the_title(self) -> None:
        """``Homework 3: Answer the questions below.`` is ``Homework 3``."""
        self.assertEqual(
            titles("Homework 3: Answer the questions below. (Due Friday, January 17)"),
            ["Homework 3"],
        )

    def test_short_subtitle_stays_in_the_title(self) -> None:
        """``Project 2: Linked Lists`` keeps its subtitle."""
        self.assertEqual(
            titles("Project 2: Linked Lists (Due Friday, January 17)"),
            ["Project 2: Linked Lists"],
        )
