"""Tests for layouts found in real syllabi but absent from the templated splits.

The first scoring of the ``real_dev`` evaluation split exposed general gaps rather
than document-specific ones: Markdown markup in titles and headings, schedule
tables with one assignment per row, a bare ``Due`` line that names the work on
the line below it, descriptions after a numbered label, numbered lists of
sentences, cancelled and review-session rows, and policy prose that mentions an
assignment noun. Each test uses invented text with the same structure.
"""

import time
import unittest

from intake.documents import Candidate, extract


def drafts(text: str) -> list[Candidate]:
    """Extract candidates from one pasted page."""
    return extract([text], "Paste")


def titles(text: str) -> list[str]:
    """Return the candidate titles of one pasted page."""
    return [row["title"] for row in drafts(text)]


class MarkdownTests(unittest.TestCase):
    """Markdown emphasis, headings and bullets around titles and courses."""

    def test_emphasis_and_open_bracket_are_not_part_of_the_title(self) -> None:
        """``**Essay 1 (Due Oct. 3)**`` is titled ``Essay 1``."""
        self.assertEqual(titles("**Essay 1 (Due Oct. 3)**"), ["Essay 1"])
        self.assertEqual(titles("#### Project A – (Due Week 2 Oct. 3)"), ["Project A"])

    def test_heading_with_institution_prefix_sets_the_course(self) -> None:
        """A ``#`` heading names the course even after an institution code."""
        rows = drafts("# UBC CPSC 330: Applied Machine Learning\nHomework 1 due Oct 3")
        self.assertEqual(rows[0]["course"], "CPSC 330")

    def test_emphasised_course_label_gives_only_the_code(self) -> None:
        """``**Course:** CS 377 — Ethics`` sets the course to ``CS 377``."""
        rows = drafts("**Course:** CS 377 — Ethics (3 credits)\nEssay 1 due Oct 3")
        self.assertEqual(rows[0]["course"], "CS 377")

    def test_plain_course_label_keeps_a_name_without_a_code(self) -> None:
        """A course label with no catalogue code is still taken whole."""
        rows = drafts("Course: Introduction to Poetry\nEssay 1 due Oct 3")
        self.assertEqual(rows[0]["course"], "Introduction to Poetry")


class TitleTests(unittest.TestCase):
    """Where a title ends."""

    def test_numbered_label_before_a_long_description(self) -> None:
        """``Homework 1: Read ... (Due ...)`` is titled ``Homework 1``."""
        text = (
            "Homework 1: Read the syllabus and write down five items. "
            "(Due Wednesday, January 15)"
        )
        self.assertEqual(titles(text), ["Homework 1"])

    def test_label_description_with_several_sentences(self) -> None:
        """The label is kept even when the description has several sentences."""
        text = (
            "Homework 2: Read the preface and introduction. In addition, "
            "complete the exercises. (Due Wednesday, January 15)"
        )
        self.assertEqual(titles(text), ["Homework 2"])

    def test_short_subtitle_after_the_colon_is_kept(self) -> None:
        """``Lab 2: Sorting`` keeps its short subtitle."""
        self.assertEqual(titles("Lab 2: Sorting due Oct 3"), ["Lab 2: Sorting"])

    def test_list_number_and_following_sentences_are_not_the_title(self) -> None:
        """``1. Name. Details ... (Due: Oct 3.)`` is titled ``Name``."""
        text = (
            "1. Design your resource set. This first step is largely an essay "
            "that defines the resources. (Due: October 3.)"
        )
        self.assertEqual(titles(text), ["Design your resource set"])

    def test_abbreviations_are_not_cut_as_sentences(self) -> None:
        """A short dotted abbreviation does not end the title."""
        self.assertEqual(titles("Intro Lab no. 3 due Oct 3"), ["Intro Lab no. 3"])


class AbbreviationTests(unittest.TestCase):
    """Assignment names written as an abbreviation with a number."""

    def test_hw_pset_and_midterm_with_numbers_are_assignments(self) -> None:
        """``hw3``, ``pset2`` and ``Midterm 1`` start candidates."""
        text = "hw3 due Oct 3\npset2 due Oct 10\nMidterm 1 on Oct 20"
        self.assertEqual(titles(text), ["hw3", "pset2", "Midterm 1"])


class TableTests(unittest.TestCase):
    """Delimited schedule rows."""

    def test_row_title_is_the_cell_naming_the_work(self) -> None:
        """The title is the cell with the assignment noun, not the whole row."""
        text = "| 9 | Feb 3 2025 | Gates and circuits | Homework 1 due 11:59 pm"
        rows = drafts(text)
        self.assertEqual([row["title"] for row in rows], ["Homework 1"])

    def test_cell_with_the_due_cue_beats_an_earlier_cell_with_a_noun(self) -> None:
        """A topic cell that mentions an exam does not name the row's work."""
        text = "| 31 | Apr 4 2025 | First pages of Exam video | Homework 6 due 11:59pm"
        self.assertEqual(titles(text), ["Homework 6"])

    def test_date_cell_and_time_cue_in_one_row_make_a_deadline(self) -> None:
        """A row's date and its ``due 11:59 pm`` note together fix the deadline."""
        text = "| 9 | Feb 3 2025 | Gates and circuits | Homework 1 due 11:59 pm"
        self.assertEqual(drafts(text)[0]["due"], "2025-02-03T23:59")

    def test_prose_with_an_earlier_date_does_not_borrow_it(self) -> None:
        """Only table rows share a date across the cue; prose does not."""
        text = "Feb 3 2025: Homework 1 due 11:59 pm"
        self.assertEqual(drafts(text)[0]["due"], "")

    def test_row_with_two_dates_is_left_for_review(self) -> None:
        """Two dates in a row are ambiguous, so the deadline stays blank."""
        text = "| 9 | Feb 3 2025 | Feb 4 2025 | Homework 1 due 11:59 pm"
        self.assertEqual(drafts(text)[0]["due"], "")

    def test_header_names_the_title_and_date_columns(self) -> None:
        """Rows under ``Assessment | Due date`` take their title from column one."""
        text = (
            "| Assessment | Due date |\n|---|---|\n"
            "| Participation | Nov 3, 11:59 pm |\n"
            "| Reading log | Nov 10, 11:59 pm |\n"
        )
        self.assertEqual(titles(text), ["Participation", "Reading log"])

    def test_csv_due_column_gives_titles_and_skips_empty_cells(self) -> None:
        """A CSV ``Due`` column lists work; rows with an empty cell are skipped."""
        text = (
            "Unit,Week,Date,Due,Topic\n"
            "One,1,2026-09-09,Trolley problem,Ethics\n"
            "One,2,2026-09-14,,Lecture only\n"
            'One,3,2026-09-16,"Scrap doll; Giant reflection","Fiction, war"\n'
        )
        self.assertEqual(
            titles(text), ["Trolley problem", "Scrap doll", "Giant reflection"]
        )

    def test_table_deadline_needs_year_and_time(self) -> None:
        """A table row with a date but no time is left for review."""
        text = "Unit,Date,Due\nOne,2026-09-09,Trolley problem\n"
        row = drafts(text)[0]
        self.assertEqual((row["due"], row["needs_date_review"]), ("", True))

    def test_table_row_with_date_and_time_cells_is_pre_filled(self) -> None:
        """A row whose date cell has a year and time keeps its deadline."""
        text = (
            "| Assignment | Due date |\n|--|--|\n| Essay 1 | Nov 3, 2026 11:59 pm |\n"
        )
        self.assertEqual(drafts(text)[0]["due"], "2026-11-03T23:59")

    def test_named_date_cell_takes_the_time_from_the_work_cell(self) -> None:
        """``Homework 1 due 11:59 pm`` plus a ``Date`` cell fixes the deadline."""
        text = (
            "| Assignment | Date |\n|--|--|\n| Homework 1 due 11:59 pm | Feb 3 2025 |\n"
        )
        self.assertEqual(drafts(text)[0]["due"], "2025-02-03T23:59")

    def test_header_tables_skip_cancelled_and_review_rows(self) -> None:
        """The exclusions apply to rows read through a header too."""
        text = (
            "| Assignment | Due date |\n|--|--|\n"
            "| (CANCELLED) Exam 1 | Feb 25 2025 |\n"
            "| Exam review session | Feb 24 2025 |\n"
            "| Participation | Mar 4 2025 |\n"
        )
        self.assertEqual(titles(text), ["Participation"])

    def test_empty_leading_cells_keep_their_columns(self) -> None:
        """``||Essay 1|date|`` has an empty first cell, so columns do not shift."""
        text = (
            "|Week|Assignment|Date|Notes|\n"
            "||Essay 1|Nov 3, 2026 5 PM|Nov 4, 2026 5 PM|\n"
        )
        row = drafts(text)[0]
        self.assertEqual((row["title"], row["due"]), ("Essay 1", "2026-11-03T17:00"))

    def test_two_column_pipe_header_without_outer_pipes(self) -> None:
        """``Assessment | Due date`` is a table even with a single pipe per row."""
        text = "Assessment | Due date\nParticipation | Nov 3, 2026 5 PM\n"
        row = drafts(text)[0]
        self.assertEqual(
            (row["title"], row["due"]), ("Participation", "2026-11-03T17:00")
        )

    def test_csv_commas_outside_tables_are_prose(self) -> None:
        """A comma-separated sentence is not read as a table."""
        text = "Essay 1, due Nov 3, 2026 at 5 PM, is worth 10%"
        self.assertEqual(drafts(text)[0]["due"], "2026-11-03T17:00")


class BareDueTests(unittest.TestCase):
    """A ``Due`` line alone names the work on the line after it."""

    def test_next_line_is_the_title_not_the_previous_topic(self) -> None:
        """The topic line above a bare ``Due`` is not an assignment."""
        text = "Tu\nJan 28\nLoops and Conditionals\nDue\nHomework: Yahtzee\n(11:59pm)\n"
        rows = drafts(text)
        self.assertEqual([row["title"] for row in rows], ["Homework: Yahtzee"])
        self.assertIn("(11:59pm)", rows[0]["excerpt"])

    def test_due_line_after_a_markdown_course_heading_has_no_title(self) -> None:
        """A recognised heading is not borrowed as the title of the next ``Due``."""
        text = "# UBC CPSC 330: Machine Learning\nDue Nov 3, 2026 at 5 PM"
        row = drafts(text)[0]
        self.assertEqual((row["course"], row["due"]), ("CPSC 330", "2026-11-03T17:00"))
        self.assertNotIn("Machine Learning", row["title"])

    def test_due_line_with_a_date_still_borrows_the_title_above(self) -> None:
        """``Due: <date>`` keeps taking its title from the line above."""
        text = "Final project\nDue Wednesday, March 27, 2026 by 5:00 pm"
        row = drafts(text)[0]
        self.assertEqual(
            (row["title"], row["due"]), ("Final project", "2026-03-27T17:00")
        )


class LeadingDueTests(unittest.TestCase):
    """A line that opens with ``Due`` but is a sentence, not a deadline."""

    def test_sentence_starting_with_due_is_not_a_deadline_for_the_line_above(
        self,
    ) -> None:
        """``Due dates will be listed in Canvas`` does not title ``Late Work``."""
        self.assertEqual(titles("Late Work\nDue dates will be listed in Canvas."), [])
        self.assertEqual(titles("Notes\nDue to holidays, class will be short."), [])
        self.assertEqual(
            titles("Late Work\nDue dates are in Canvas; a 50% scale applies."), []
        )

    def test_due_line_with_a_time_still_belongs_to_the_line_above(self) -> None:
        """``Due 5 PM Friday`` and ``Due Nov 3`` keep their titles."""
        self.assertEqual(titles("Final project\nDue 5 PM Friday"), ["Final project"])
        self.assertEqual(titles("Final project\nDue Nov 3"), ["Final project"])
        self.assertEqual(titles("Final project\nDue next Friday"), ["Final project"])


class NotAnAssignmentTests(unittest.TestCase):
    """Lines that mention work without assigning it."""

    def test_cancelled_rows_are_dropped(self) -> None:
        """A cancelled exam is not an assignment."""
        self.assertEqual(titles("(CANCELLED) Exam 1 on Feb 25"), [])
        self.assertEqual(titles("Exam 1 on Mar 4"), ["Exam 1"])

    def test_review_sessions_are_dropped(self) -> None:
        """Exam review sessions are not assignments, but peer review is."""
        self.assertEqual(titles("Exam 1 - Review on Feb 24"), [])
        self.assertEqual(titles("Midterm review session"), [])
        self.assertEqual(titles("Peer review due Oct 3"), ["Peer review"])

    def test_review_row_closes_the_pending_assignment(self) -> None:
        """A review row does not become part of the assignment above it."""
        text = "Homework 1 due Oct 3\nExam review Oct 5\n"
        rows = drafts(text)
        self.assertEqual([row["title"] for row in rows], ["Homework 1"])
        self.assertNotIn("Oct 5", rows[0]["excerpt"])

    def test_policy_sentences_are_not_assignments(self) -> None:
        """Rules with a modal verb or a negation do not start a candidate."""
        for line in (
            "All lab reports must follow the template.",
            "There will be two problem set assignments this semester.",
            "There is no final exam in this course.",
            "Each hour late will penalize your total lab grade by 1%.",
        ):
            with self.subTest(line=line):
                self.assertEqual(titles(line), [])

    def test_assignment_noun_late_in_a_long_sentence_is_ignored(self) -> None:
        """A noun far into a long sentence does not start a candidate."""
        line = "To turn in each lab, run the packaging script and upload the archive."
        self.assertEqual(titles(line), [])

    def test_dated_cue_overrides_the_prose_filter(self) -> None:
        """A modal sentence with a dated due cue is still an assignment."""
        line = "Your report must be handed in; it is due Nov 3, 2026 at 5 PM."
        self.assertEqual(drafts(line)[0]["due"], "2026-11-03T17:00")


class LongInputTests(unittest.TestCase):
    """Title and heading rules stay fast on adversarial whitespace and verbs."""

    def test_repeated_spaces_and_verbs_are_linear(self) -> None:
        """Long runs of spaces or ``will be`` do not stall extraction."""
        start = time.monotonic()
        for text in (
            "# AB" + " " * 20_000 + "x",
            "Homework 1" + " :" * 5_000 + " due Nov 3",
            "Homework 1 " + "will be " * 5_000 + "due Nov 3",
            "Homework" + " " * 20_000 + "1: " + "word " * 20,
        ):
            drafts(text)
        self.assertLess(time.monotonic() - start, 5.0)

    def test_trailing_verbs_are_all_dropped(self) -> None:
        """``Midterm will be on`` loses every trailing connector."""
        self.assertEqual(titles("Midterm 1 will be on Oct 20"), ["Midterm 1"])
