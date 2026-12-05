"""Grading weights: rules patterns, quote parsing, matching and priority.

Pure unit tests of ``intake.weights`` on literal strings. Nothing here touches
the disk, the environment or a database.
"""

import time
import unittest
from collections.abc import Sequence

from evaluation.intake.weights_eval import FIXTURES, evaluate_weights
from intake.documents import Candidate
from intake.weights import (
    HIGH_FROM,
    LOW_BELOW,
    Weight,
    annotate,
    extract_weights,
    match_category,
    percent_for,
    suggest_priority,
)


def read_rules(text: str) -> dict[str, float]:
    """Return ``{category: percent}`` that the rules read from ``text``."""
    return {w["category"]: w["percent"] for w in extract_weights([text])}


def weight(category: str, percent: float) -> Weight:
    """Build a weight as the readers would, with a stand-in quote."""
    return {
        "category": category,
        "percent": percent,
        "quote": f"{category} {percent:g}%",
        "page": 1,
        "reader": "built-in",
    }


def draft(title: str, priority: str = "normal") -> Candidate:
    """Build a draft as the readers produce it."""
    return {
        "id": title,
        "title": title,
        "course": "CS 101",
        "due": "",
        "suggested_due": "",
        "minutes": None,
        "priority": priority,
        "source": "syllabus.pdf",
        "page": 1,
        "excerpt": title,
        "note": "",
        "needs_date_review": True,
        "reader": "built-in",
    }


class RulePatternTests(unittest.TestCase):
    """Deterministic patterns for percentages stated as grade weights."""

    def test_a_markdown_table(self) -> None:
        """Rows of a Component | Weight table give one weight each."""
        text = (
            "| Component | Weight |\n|---|---|\n"
            "| Problem sets | 30% |\n| Midterm | 20% |\n"
        )
        self.assertEqual(read_rules(text), {"Problem sets": 30, "Midterm": 20})

    def test_a_bare_number_under_a_weight_header(self) -> None:
        """A column headed with a weight word may hold plain numbers."""
        text = "Item\tPercent of grade\nQuizzes\t10\nLabs\t30\n"
        self.assertEqual(read_rules(text), {"Quizzes": 10, "Labs": 30})

    def test_a_bare_number_without_a_weight_header_is_not_a_weight(self) -> None:
        """Numbers in other columns (points, week numbers) are never weights."""
        text = "Item\tPoints\nQuizzes\t10\nLabs\t30\n"
        self.assertEqual(read_rules(text), {})

    def test_a_csv_table(self) -> None:
        """A comma table with a Weight column is read like a pipe table."""
        text = "Assessment,Weight,Due\nHomework,20%,weekly\nProject,30%,Dec 10\n"
        self.assertEqual(read_rules(text), {"Homework": 20, "Project": 30})

    def test_a_list_with_a_total_line(self) -> None:
        """A total is not a category."""
        text = "Grading\n- Essays: 45%\n- Final exam: 55%\n- Total: 100%\n"
        self.assertEqual(read_rules(text), {"Essays": 45, "Final exam": 55})

    def test_percent_first_list_in_a_grading_section(self) -> None:
        """``30% Homework`` counts under a grading heading."""
        text = "Grade breakdown\n30% Homework assignments\n70% Final exam\n"
        self.assertEqual(
            read_rules(text), {"Homework assignments": 30, "Final exam": 70}
        )

    def test_percent_first_outside_a_grading_section_is_ignored(self) -> None:
        """Without a grading cue, ``30% Homework`` could be anything."""
        self.assertEqual(read_rules("30% Homework\n"), {})

    def test_percent_of_the_grade(self) -> None:
        """``30% of the grade`` names the category before or after it."""
        self.assertEqual(
            read_rules("Problem sets: 30% of the grade\n"), {"Problem sets": 30}
        )
        self.assertEqual(
            read_rules("Problem sets are worth 30% of the grade.\n"),
            {"Problem sets": 30},
        )
        self.assertEqual(
            read_rules("30% of the grade is based on problem sets.\n"),
            {"problem sets": 30},
        )

    def test_a_bare_percent_of_the_grade_has_no_category(self) -> None:
        """A weight with no named category is left out, not guessed."""
        self.assertEqual(read_rules("It is 30% of the grade.\n"), {})

    def test_spaced_parenthesised_percent(self) -> None:
        """``Midterm (20 %)`` is a weight."""
        self.assertEqual(read_rules("Midterm (20 %)\n"), {"Midterm": 20})

    def test_percent_and_per_cent_words(self) -> None:
        """``percent`` and ``per cent`` are read like ``%``, with decimals."""
        text = "Participation: 10 percent\nFinal exam worth 27.5 per cent\n"
        self.assertEqual(read_rules(text), {"Participation": 10, "Final exam": 27.5})

    def test_an_inline_list_in_one_sentence(self) -> None:
        """Each percent takes the words just before it as its category."""
        text = (
            "Your grade is based on problem sets (30%), a midterm (20%) "
            "and a final project (50%).\n"
        )
        self.assertEqual(
            read_rules(text),
            {"problem sets": 30, "midterm": 20, "final project": 50},
        )

    def test_worth_and_counts_for_and_makes_up(self) -> None:
        """Cue verbs separate the category from the number."""
        text = (
            "The midterm counts for 20% of your final grade. "
            "Class participation makes up the remaining 10%.\n"
        )
        self.assertEqual(read_rules(text), {"midterm": 20, "Class participation": 10})

    def test_points_out_of_a_course_total(self) -> None:
        """Points count only with a course total in the same sentence."""
        text = "The final exam is worth 200 points out of 1000 total course points.\n"
        self.assertEqual(read_rules(text), {"final exam": 20})

    def test_points_out_of_100_without_a_course_total_is_not_a_weight(self) -> None:
        """``worth 15 points out of 100`` may be a score within one assignment."""
        self.assertEqual(
            read_rules("Each pre-lab quiz is worth 15 points out of 100.\n"), {}
        )

    def test_percents_that_are_not_weights(self) -> None:
        """Penalties, grade scales, thresholds and attendance are not weights."""
        for line in (
            "100% attendance required",
            "100% attendance is required at lab sessions.",
            "Attendance: 100% required",
            "Late work loses 10% per day.",
            "Late homework: 10% off per day",
            "A 93-100%, A- 90-92%",
            "A: 93-100%",
            "A passing grade is 60% or higher.",
            "About 70% of students finish in two hours.",
            "Three papers, 20 percent each",
            "Total: 100%",
            "Lectures are recorded, so 100% attendance is not required.",
        ):
            with self.subTest(line=line):
                self.assertEqual(read_rules(line + "\n"), {})

    def test_the_same_category_with_two_values_is_dropped(self) -> None:
        """Conflicting statements are left for the student, not averaged."""
        text = (
            "Grading\nHomework 20%\nLabs 30%\n"
            "Update: homework is now 30% of the grade.\n"
        )
        self.assertEqual(read_rules(text), {"Labs": 30})

    def test_the_same_value_twice_is_kept_once(self) -> None:
        """A weight repeated in a table and a sentence is one weight."""
        text = "Homework 30%\nHomework is worth 30% of the grade.\n"
        self.assertEqual(len(extract_weights([text])), 1)

    def test_a_weight_out_of_range_is_not_a_weight(self) -> None:
        """Numbers over 100 or at zero are ignored."""
        self.assertEqual(read_rules("Homework 130%\n"), {})
        self.assertEqual(read_rules("Homework 0%\n"), {})

    def test_the_quote_and_page_are_the_source_line(self) -> None:
        """Each weight keeps the line it came from and its page."""
        [only] = extract_weights(["Welcome\n", "Grading\nProblem sets 30%\n"])
        self.assertEqual(only["quote"], "Problem sets 30%")
        self.assertEqual(only["page"], 2)
        self.assertEqual(only["reader"], "built-in")

    def test_the_category_column_is_chosen_by_its_header(self) -> None:
        """``Week`` is not the category when ``Assessment`` is a column."""
        text = "Week,Assessment,Weight\nWeek 1,Homework,20%\n"
        self.assertEqual(read_rules(text), {"Homework": 20})

    def test_several_unnamed_columns_give_no_category_column(self) -> None:
        """With no recognised header the first column is not guessed."""
        text = "Week,Topic,Weight\nWeek 1,Graphs,20%\n"
        self.assertEqual(read_rules(text), {})

    def test_a_policy_qualifier_after_a_percent_first_entry(self) -> None:
        """``100% Attendance (required)`` is a requirement, not a weight."""
        text = "Grading\n100% Attendance (required)\n30% Homework (weekly)\n"
        self.assertEqual(read_rules(text), {"Homework": 30})

    def test_a_very_long_line_in_a_csv_table_is_skipped(self) -> None:
        """Text the csv reader cannot decode is not a row, and never an error."""
        text = "Assessment,Weight\nHomework,20%\n" + "x" * 140_000 + "\n"
        self.assertEqual(read_rules(text), {"Homework": 20})

    def test_the_quote_keeps_the_category_and_the_number(self) -> None:
        """A long preamble does not push the evidence out of the quote."""
        line = "word " * 120 + ": Homework 30%"
        [only] = extract_weights([line])
        self.assertLessEqual(len(only["quote"]), 300)
        self.assertIn("Homework 30%", only["quote"])

    def test_a_spaced_hyphen_is_a_separator_not_a_range(self) -> None:
        """``Paper 1 - 10%`` is a weight; ``93-100%`` and ``90 to 92%`` are not."""
        self.assertEqual(
            read_rules("Response Paper 1 - 10%\n"), {"Response Paper 1": 10}
        )
        self.assertEqual(read_rules("A: 93-100%\n"), {})
        self.assertEqual(read_rules("B: 80 to 89%\n"), {})

    def test_markdown_markup_and_dashes(self) -> None:
        """Bold, bullets and typographic dashes do not hide a weight."""
        self.assertEqual(
            read_rules("* **Final project** – 40%\n"), {"Final project": 40}
        )


class LinearTimeTests(unittest.TestCase):
    """Hostile text must not make the patterns slow (no ReDoS)."""

    SIZE = 20_000
    LIMIT_SECONDS = 1.0

    def seconds(self, text: str) -> float:
        """Return the seconds :func:`extract_weights` takes on ``text``."""
        start = time.perf_counter()
        extract_weights([text])
        return time.perf_counter() - start

    def test_pathological_lines_finish_quickly(self) -> None:
        """Long runs of digits, spaces, percent signs and words stay fast."""
        half = self.SIZE // 2
        hostile = {
            "digits": "1" * self.SIZE + "%",
            "spaces": "5" + " " * self.SIZE + "%",
            "percents": "%" * self.SIZE,
            "digit-space": "1 " * half + "%",
            "words": "a " * half + "30%",
            "decimals": "1." * half + "5%",
            "brackets": "(" * self.SIZE + "20 %",
            "separators": ":" * self.SIZE + " 30%",
            "pipes": "|" * self.SIZE,
            "repeated": "Homework 30% " * (self.SIZE // 13),
            "cue": "of the grade " * (self.SIZE // 13),
            "tabs": "a\t" * half + "30%",
        }
        for name, text in hostile.items():
            with self.subTest(name=name):
                self.assertLess(self.seconds(text), self.LIMIT_SECONDS)

    def test_work_grows_roughly_linearly(self) -> None:
        """Eight times the text takes far less than eight-squared the time."""
        line = "word " * 20 + "(30%) "
        small, large = line * 100, line * 800
        first = min(self.seconds(small) for _ in range(3))
        second = min(self.seconds(large) for _ in range(3))
        self.assertLess(second, max(first, 0.001) * 8 * 6)

    def test_percent_for_is_fast_on_hostile_quotes(self) -> None:
        """The grounded number parser is linear too."""
        start = time.perf_counter()
        percent_for("Homework", "Homework " + "1" * self.SIZE + "%")
        self.assertLess(time.perf_counter() - start, self.LIMIT_SECONDS)


class PercentForTests(unittest.TestCase):
    """Our own parse of the number in a model-supplied quote."""

    def test_a_single_percent(self) -> None:
        """The number comes from the quote."""
        self.assertEqual(percent_for("Problem sets", "Problem sets 30%"), 30.0)

    def test_the_percent_after_the_category_wins(self) -> None:
        """A row that lists several categories gives each its own number."""
        quote = "Problem sets 30%, Midterm 20%"
        self.assertEqual(percent_for("Midterm", quote), 20.0)
        self.assertEqual(percent_for("Problem sets", quote), 30.0)

    def test_the_percent_before_the_category(self) -> None:
        """``30% Homework`` is read when nothing follows."""
        self.assertEqual(percent_for("Homework", "30% Homework"), 30.0)

    def test_a_category_between_two_percents_is_ambiguous(self) -> None:
        """Either number could belong to it, so neither is taken."""
        self.assertIsNone(percent_for("Problem sets", "30% Problem sets 20%"))

    def test_no_percent_no_number(self) -> None:
        """A quote without a percent gives no weight."""
        self.assertIsNone(percent_for("Homework", "Homework is graded weekly"))

    def test_the_category_must_be_in_the_quote(self) -> None:
        """Whole words only: ``Lab`` is not in ``Syllabus``."""
        self.assertIsNone(percent_for("Lab", "Syllabus 30%"))
        self.assertEqual(percent_for("lab", "Lab 30%"), 30.0)

    def test_a_penalty_is_not_a_weight(self) -> None:
        """The same filters as the rules apply."""
        self.assertIsNone(percent_for("Late work", "Late work loses 10% per day"))

    def test_a_distant_percent_is_not_taken(self) -> None:
        """A number far from the category belongs to something else."""
        far = "Homework " + "is something we talk about at length " * 3 + "30%"
        self.assertIsNone(percent_for("Homework", far))

    def test_a_number_after_another_entry_belongs_to_that_entry(self) -> None:
        """A clause boundary between category and number stops the match."""
        quote = "Homework is graded weekly; Labs: 30%"
        self.assertIsNone(percent_for("Homework", quote))
        self.assertEqual(percent_for("Labs", quote), 30.0)
        self.assertEqual(percent_for("Final project", "Final project: 40%"), 40.0)
        self.assertEqual(percent_for("Final", "Final: worth 40% of the grade"), 40.0)


class MatchingTests(unittest.TestCase):
    """A category belongs to a draft only on whole words, and never by guess."""

    WEIGHTS = (
        weight("Problem sets", 30),
        weight("Final project", 40),
        weight("Midterm", 20),
        weight("Participation", 10),
    )

    def category(self, title: str, weights: Sequence[Weight] | None = None) -> str:
        """Return the matched category for ``title`` (``""`` when none)."""
        found = match_category(title, weights or self.WEIGHTS)
        return found["category"] if found else ""

    def test_numbered_items_belong_to_a_plural_category(self) -> None:
        """``Problem Set 3`` is in ``Problem sets``."""
        self.assertEqual(self.category("Problem Set 3"), "Problem sets")
        self.assertEqual(self.category("problem set 12: graphs"), "Problem sets")

    def test_a_longer_title_containing_the_category(self) -> None:
        """``Final Project Report`` is in ``Final project``."""
        self.assertEqual(self.category("Final Project Report"), "Final project")

    def test_a_different_kind_of_work_is_unmatched(self) -> None:
        """No word overlap means no match: leave it alone."""
        self.assertEqual(self.category("Reading response 4"), "")
        self.assertEqual(self.category("Final Exam"), "")

    def test_a_modifier_alone_does_not_match_other_work(self) -> None:
        """A category with no kind-of-work word must equal the title."""
        weights = (weight("Final", 30), weight("Participation", 10))
        self.assertEqual(self.category("Final Project Report", weights), "")
        self.assertEqual(self.category("Final", weights), "Final")
        self.assertEqual(self.category("Participation 3", weights), "Participation")

    def test_part_of_a_word_is_not_a_match(self) -> None:
        """``Lab`` is not in ``Syllabus quiz``."""
        self.assertEqual(self.category("Syllabus quiz", (weight("Lab", 10),)), "")

    def test_the_longest_category_wins(self) -> None:
        """``Final project`` beats ``Project`` for ``Final Project Report``."""
        weights = (weight("Project", 20), weight("Final project", 40))
        self.assertEqual(
            self.category("Final Project Report", weights), "Final project"
        )
        self.assertEqual(self.category("Project Proposal", weights), "Project")

    def test_a_tie_between_categories_is_unmatched(self) -> None:
        """Two equally good categories means we do not guess."""
        weights = (weight("Project", 20), weight("Report", 20))
        self.assertEqual(self.category("Project Report", weights), "")

    def test_a_numbered_category_matches_only_its_number(self) -> None:
        """``Response Paper 1`` is not ``Response Paper 10``."""
        weights = (weight("Response Paper 1", 10),)
        self.assertEqual(self.category("Response Paper 1", weights), "Response Paper 1")
        self.assertEqual(self.category("Response Paper 10", weights), "")
        self.assertEqual(self.category("Response Paper 2", weights), "")

    def test_plurals_and_case(self) -> None:
        """Plural forms and capitals do not matter."""
        weights = (weight("Quizzes", 10), weight("Essays", 20), weight("Labs", 5))
        self.assertEqual(self.category("QUIZ 2", weights), "Quizzes")
        self.assertEqual(self.category("Essay 1", weights), "Essays")
        self.assertEqual(self.category("Lab 4", weights), "Labs")

    def test_a_generic_trailing_word_is_ignored(self) -> None:
        """``Homework assignments`` still holds ``Homework 2``."""
        weights = (weight("Homework assignments", 30),)
        self.assertEqual(self.category("Homework 2", weights), "Homework assignments")

    def test_no_weights_no_match(self) -> None:
        """An empty table matches nothing."""
        self.assertIsNone(match_category("Problem Set 1", ()))


class PriorityTests(unittest.TestCase):
    """One threshold rule on the per-item weight."""

    def test_thresholds(self) -> None:
        """At least 15% is High, under 5% is Low, otherwise Normal."""
        self.assertEqual((HIGH_FROM, LOW_BELOW), (15.0, 5.0))
        self.assertEqual(suggest_priority(40), "high")
        self.assertEqual(suggest_priority(15), "high")
        self.assertEqual(suggest_priority(14.9), "normal")
        self.assertEqual(suggest_priority(5), "normal")
        self.assertEqual(suggest_priority(4.9), "low")
        self.assertEqual(suggest_priority(0.5), "low")


class AnnotateTests(unittest.TestCase):
    """Suggestions are attached to drafts, never applied."""

    def test_per_item_weight_is_the_category_weight_over_its_count(self) -> None:
        """Five problem sets share 30%: 6% each, Normal."""
        drafts = [draft(f"Problem Set {n}") for n in range(1, 6)]
        annotate(drafts, [weight("Problem sets", 30)])
        suggestion = drafts[0].get("priority_suggestion")
        self.assertIsNotNone(suggestion)
        assert suggestion is not None
        self.assertEqual(suggestion["items"], 5)
        self.assertEqual(suggestion["per_item"], 6.0)
        self.assertEqual(suggestion["percent"], 30.0)
        self.assertEqual(suggestion["category"], "Problem sets")
        self.assertEqual(suggestion["quote"], "Problem sets 30%")
        self.assertEqual(suggestion["priority"], "normal")

    def test_a_single_item_carries_the_whole_weight(self) -> None:
        """One final project at 40% is High."""
        drafts = [draft("Final Project Report")]
        annotate(drafts, [weight("Final project", 40)])
        suggestion = drafts[0].get("priority_suggestion")
        assert suggestion is not None
        self.assertEqual(suggestion["priority"], "high")

    def test_many_small_items_are_low(self) -> None:
        """Ten quizzes at 10% are 1% each."""
        drafts = [draft(f"Quiz {n}") for n in range(1, 11)]
        annotate(drafts, [weight("Quizzes", 10)])
        suggestion = drafts[3].get("priority_suggestion")
        assert suggestion is not None
        self.assertEqual(suggestion["priority"], "low")

    def test_the_draft_priority_is_never_changed(self) -> None:
        """A suggestion is advice; the draft keeps what the student sees."""
        drafts = [draft("Final Project Report", priority="low")]
        annotate(drafts, [weight("Final project", 40)])
        self.assertEqual(drafts[0]["priority"], "low")

    def test_unmatched_drafts_get_no_suggestion(self) -> None:
        """No match, no key."""
        drafts = [draft("Reading response 4")]
        annotate(drafts, [weight("Final project", 40)])
        self.assertNotIn("priority_suggestion", drafts[0])

    def test_the_share_is_classified_before_it_is_rounded(self) -> None:
        """Three drafts sharing 44.99% are under 15% each, however it displays."""
        drafts = [draft(f"Project {n}") for n in (1, 2, 3)]
        annotate(drafts, [weight("Project", 44.99)])
        high = drafts[0].get("priority_suggestion")
        assert high is not None
        self.assertEqual((high["per_item"], high["priority"]), (15.0, "normal"))
        again = [draft(f"Quiz {n}") for n in (1, 2, 3)]
        annotate(again, [weight("Quiz", 14.99)])
        low = again[0].get("priority_suggestion")
        assert low is not None
        self.assertEqual((low["per_item"], low["priority"]), (5.0, "low"))

    def test_a_shorter_excerpt_of_the_grading_line_is_not_an_assignment(self) -> None:
        """A draft that quotes only the start of the statement is not counted."""
        statement = draft("Final project")
        statement["excerpt"] = "Final project"
        dated = draft("Final Project Report")
        dated["excerpt"] = "Final Project Report due Dec 18, 2026 at 5 PM"
        found = weight("Final project", 24)
        found["quote"] = "Final project: 24% of the grade"
        annotate([statement, dated], [found])
        self.assertNotIn("priority_suggestion", statement)
        suggestion = dated.get("priority_suggestion")
        assert suggestion is not None
        self.assertEqual((suggestion["items"], suggestion["priority"]), (1, "high"))

    def test_no_weights_no_suggestions(self) -> None:
        """Documents without weights are untouched."""
        drafts = [draft("Final Project Report")]
        annotate(drafts, [])
        self.assertNotIn("priority_suggestion", drafts[0])

    def test_the_grading_line_itself_is_not_an_assignment(self) -> None:
        """A draft made from a weight statement is neither counted nor annotated."""
        statement = draft("Final project 40%")
        statement["excerpt"] = "Final project 40%"
        dated = draft("Final Project Report")
        dated["excerpt"] = "Final Project Report due Dec 18, 2026 at 5 PM"
        annotate([statement, dated], [weight("Final project", 40)])
        self.assertNotIn("priority_suggestion", statement)
        suggestion = dated.get("priority_suggestion")
        assert suggestion is not None
        self.assertEqual(suggestion["items"], 1)

    def test_an_assignment_that_states_its_own_weight_keeps_its_suggestion(
        self,
    ) -> None:
        """``Project 1 (15%) due Oct 5`` is both a weight and an assignment."""
        line = "Project 1 (15%) due Oct 5, 2026 at 5 PM"
        [stated] = extract_weights([line])
        assignment = draft("Project 1")
        assignment["excerpt"] = line
        annotate([assignment], [stated])
        suggestion = assignment.get("priority_suggestion")
        assert suggestion is not None
        self.assertEqual(suggestion["priority"], "high")


class FixtureEvaluationTests(unittest.TestCase):
    """The labelled fixtures behind the ``weights`` block of the evaluation."""

    def test_the_fixtures_score_without_wrong_matches(self) -> None:
        """Precision is perfect: no wrong weight and no wrong category."""
        report = evaluate_weights()
        self.assertEqual(report["documents"], len(report["by_document"]))
        self.assertEqual(report["wrong_matches"], 0)
        # Precision and recall both fail on an extractor that returns nothing.
        self.assertGreater(report["gold_weights"], 0)
        self.assertGreater(report["gold_titles"], 0)
        rates = (
            report["extraction_precision"],
            report["extraction_recall"],
            report["matching_precision"],
            report["matching_recall"],
        )
        for found in rates:
            self.assertGreater(found["n"], 0)
            self.assertEqual(found["correct"], found["n"])

    def test_the_fixtures_include_negative_cases(self) -> None:
        """Some labelled documents have no weights at all."""
        self.assertTrue(FIXTURES.is_file())
        report = evaluate_weights()
        self.assertTrue(any(d["gold"] == 0 for d in report["by_document"]))
