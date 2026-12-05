"""Grounded grade weights: a model proposes, our code checks and parses.

The model returns a category and a quote for each weight. A weight is kept
only when the quote is in the document (within one page), names the category,
and our own parser finds the number in it. Whatever number the model writes
is ignored. The same single request that reads the deadlines asks for them.
"""

import json
import unittest
from collections.abc import Sequence

from agent.llm import Message, ModelReply
from intake.assisted import (
    SYSTEM_PROMPT,
    WEIGHTS_REQUEST,
    Reader,
    Reading,
    read_document,
)

SYLLABUS = (
    "CS 101 Spring 2026\n"
    "Grading\n"
    "Problem sets 30%, Midterm 20%\n"
    "Final project: 40% of the grade\n"
    "Late work loses 10% per day.\n"
    "Homework 1 due Friday, Feb 6, 2026 at 11:59 PM\n"
)


class FakeModel:
    """A chat model that returns one fixed reply and records its calls."""

    name = "fake-model"

    def __init__(self, answer: str) -> None:
        """Answer every call with ``answer``."""
        self.answer = answer
        self.calls: list[list[Message]] = []

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Record the messages and tools, and return the fixed reply."""
        self.calls.append(list(messages))
        self.tools = list(tools)
        return ModelReply(content=self.answer)


def grounded(
    weights: list[object], pages: Sequence[str] = (SYLLABUS,)
) -> tuple[Reading, FakeModel]:
    """Read ``pages`` with a model that answers with ``weights`` and no items."""
    model = FakeModel(json.dumps({"items": [], "weights": weights}))
    return read_document(list(pages), "paste", "UTC", model), model


def proposed(category: str, quote: str, **extra: object) -> dict[str, object]:
    """One weight as the model proposes it."""
    return {"category": category, "source_quote": quote, **extra}


def categories(reading: Reading) -> list[str]:
    """Return the categories of a reading's weights."""
    return [w["category"] for w in reading.weights]


class GroundedWeightTests(unittest.TestCase):
    """A model's weight counts only when its quote is the document's own."""

    def test_a_quoted_weight_is_parsed_by_our_code(self) -> None:
        """The number is the one in the quote, whatever the model says."""
        reading, _ = grounded(
            [proposed("Final project", "Final project: 40% of the grade", percent=90)]
        )
        found = {w["category"]: w for w in reading.weights}
        self.assertEqual(found["Final project"]["percent"], 40.0)
        self.assertEqual(found["Final project"]["reader"], "assistant")
        self.assertEqual(found["Final project"]["page"], 1)
        self.assertEqual(
            found["Final project"]["quote"], "Final project: 40% of the grade"
        )

    def test_a_fabricated_quote_is_rejected_and_counted(self) -> None:
        """A quote that is not in the document never becomes a weight."""
        reading, _ = grounded([proposed("Quizzes", "Quizzes 25% of the grade")])
        self.assertNotIn("Quizzes", categories(reading))
        self.assertEqual(reading.dropped_weights, 1)

    def test_a_quote_without_a_percent_is_rejected(self) -> None:
        """No number in the quote means nothing to parse."""
        reading, _ = grounded([proposed("Homework", "Homework 1 due Friday")])
        self.assertEqual(reading.dropped_weights, 1)

    def test_a_category_not_in_its_quote_is_rejected(self) -> None:
        """The category must be named by the quote it points at."""
        reading, _ = grounded([proposed("Quizzes", "Problem sets 30%, Midterm 20%")])
        self.assertEqual(reading.dropped_weights, 1)

    def test_a_quote_that_is_not_a_weight_is_rejected(self) -> None:
        """A penalty percent is not a weight, even when quoted exactly."""
        reading, _ = grounded([proposed("Late work", "Late work loses 10% per day.")])
        self.assertEqual(reading.dropped_weights, 1)
        self.assertNotIn("Late work", categories(reading))

    def test_a_quote_split_across_pages_is_rejected(self) -> None:
        """A quote must sit on one page."""
        reading, _ = grounded(
            [proposed("Midterm", "Midterm 20%")], pages=("Grading Midterm", "20% rest")
        )
        self.assertEqual(reading.dropped_weights, 1)

    def test_malformed_entries_are_dropped_without_failing(self) -> None:
        """Wrong shapes are counted; the rest of the reply still counts."""
        reading, _ = grounded(
            ["Midterm 20%", 7, {"category": 5}, proposed("Midterm", "Midterm 20%")]
        )
        self.assertIn("Midterm", categories(reading))
        self.assertEqual(reading.dropped_weights, 3)

    def test_rules_weights_fill_in_what_the_model_left_out(self) -> None:
        """The rules read the document too, so a quiet model loses nothing."""
        reading, _ = grounded([])
        self.assertEqual(
            set(categories(reading)), {"Problem sets", "Midterm", "Final project"}
        )
        self.assertTrue(all(w["reader"] == "built-in" for w in reading.weights))

    def test_a_model_weight_and_the_same_rules_weight_are_one_row(self) -> None:
        """One row per category, whoever found it."""
        reading, _ = grounded([proposed("Midterm", "Problem sets 30%, Midterm 20%")])
        midterms = [w for w in reading.weights if w["category"] == "Midterm"]
        self.assertEqual(len(midterms), 1)
        self.assertEqual(midterms[0]["percent"], 20.0)
        self.assertEqual(midterms[0]["reader"], "assistant")

    def test_a_reply_without_weights_still_reads_items(self) -> None:
        """Replies with items only are unchanged, and the rules fill the table."""
        model = FakeModel(json.dumps({"items": []}))
        reading = read_document([SYLLABUS], "paste", "UTC", model)
        self.assertEqual(reading.reader, Reader.ASSISTANT)
        self.assertEqual(reading.dropped_weights, 0)
        self.assertIn("Midterm", categories(reading))

    def test_weights_are_asked_for_after_the_fence_in_one_request(self) -> None:
        """The system prompt is unchanged; the request is one trusted paragraph."""
        _, model = grounded([])
        [messages] = model.calls
        self.assertEqual(messages[0]["content"], SYSTEM_PROMPT)
        user = str(messages[1]["content"])
        self.assertTrue(user.rstrip().endswith(WEIGHTS_REQUEST.rstrip()))
        self.assertEqual(user.count("<untrusted_data"), 1)

    def test_the_built_in_reader_still_reads_weights(self) -> None:
        """Without a key the rules' weights are in the reading."""
        reading = read_document([SYLLABUS], "paste", "UTC", None)
        self.assertIn("Midterm", categories(reading))
        self.assertEqual(reading.model_requests, 0)

    def test_drafts_in_the_reading_carry_a_suggestion_not_a_priority(self) -> None:
        """A matched draft gets advice only; its own priority stays Normal."""
        document = SYLLABUS + "Final Project Report due Dec 10, 2026 at 5 PM\n"
        reading = read_document([document], "paste", "UTC", None)
        [draft] = [
            d for d in reading.candidates if d["title"] == "Final Project Report"
        ]
        self.assertEqual(draft["priority"], "normal")
        suggestion = draft.get("priority_suggestion")
        assert suggestion is not None
        self.assertEqual(suggestion["priority"], "high")
        self.assertEqual(suggestion["category"], "Final project")
        # The grading line itself was drafted by the rules, but is not counted.
        self.assertEqual(suggestion["items"], 1)
        [statement] = [
            d
            for d in reading.candidates
            if d["excerpt"].startswith("Final project: 40% of the grade")
        ]
        self.assertNotIn("priority_suggestion", statement)

    def test_a_quote_that_starts_inside_a_number_is_rejected(self) -> None:
        """``5% Homework`` is the tail of ``15% Homework``, not a 5% weight."""
        reading, _ = grounded(
            [proposed("Homework", "5% Homework")], pages=("Grading\n15% Homework\n",)
        )
        self.assertNotIn(5.0, [w["percent"] for w in reading.weights])
        self.assertEqual(reading.dropped_weights, 1)

    def test_conflicting_statements_are_dropped_even_if_one_is_proposed(self) -> None:
        """The model quoting one of two stated values cannot settle the conflict."""
        page = "Grading\nHomework 20%\nHomework is now 30% of the grade.\n"
        reading, _ = grounded(
            [proposed("Homework", "Homework is now 30% of the grade.")], pages=(page,)
        )
        self.assertNotIn("Homework", categories(reading))

    def test_the_same_value_from_both_readers_is_one_row(self) -> None:
        """Agreement between the model and the rules is not a conflict."""
        page = "Grading\nHomework 30%\n"
        reading, _ = grounded([proposed("Homework", "Homework 30%")], pages=(page,))
        self.assertEqual(categories(reading), ["Homework"])
