"""Quoted-source answers: retrieval, verbatim validation, not-found, injection."""

import unittest
from typing import Any

from agent.sources import NOT_FOUND_REPLY, Passage, cut, search_passages, validate_quote
from agent.tests.test_agent_api import (
    INJECTION,
    AgentHarness,
    Step,
    assignment,
    call,
    say,
)

POLICY = (
    "Late Policy\n"
    "Assignments submitted after the deadline lose 10% per day, up to three days.\n"
    "After three days no credit is given.\n"
    "Exams\n"
    "The final exam is cumulative and covers all lectures."
)
OTHER_ID = "0b6a2f1e-3a4b-4c55-9a0b-0f6a6a4a1111"


def task(
    excerpt: str, course: str = "COMS 4995", source: str = "syllabus.pdf"
) -> dict[str, Any]:
    """A saved-assignment row as ``planning_inputs`` returns it."""
    return {"excerpt": excerpt, "course": course, "source": source, "page": 2}


class SearchTests(unittest.TestCase):
    """Passage search reuses the shared keyword retrieval."""

    def test_finds_policy_with_alias_and_typo(self) -> None:
        """Typos are corrected and passages carry their source and page."""
        (hit, *_) = search_passages(
            [task(POLICY)], "whats the late " + "pol" + "cy for 4995"
        )
        self.assertIn("lose 10% per day", hit.text)
        self.assertEqual((hit.source, hit.page, hit.id), ("syllabus.pdf", 2, "p1"))

    def test_course_filter_ignores_case_and_spacing(self) -> None:
        """A course filter keeps only that course."""
        rows = [
            task(POLICY),
            task("Late work is never accepted.", "HIST 210"),
            task("Late work is free.", "MCOMS 49950"),
        ]
        found = search_passages(rows, "late", "coms4995")
        self.assertEqual({p.course for p in found}, {"COMS 4995"})

    def test_first_id_keeps_ids_unique(self) -> None:
        """A later search can number passages after earlier ones."""
        (hit, *_) = search_passages([task(POLICY)], "late", first_id=4)
        self.assertEqual(hit.id, "p4")

    def test_nothing_matches(self) -> None:
        """An unrelated question finds nothing; a stopword-only one too."""
        self.assertEqual(search_passages([task(POLICY)], "mitochondria"), [])
        self.assertEqual(search_passages([task(POLICY)], "what is the"), [])

    def test_cut_slices_long_lines(self) -> None:
        """Long text is cut into bounded passages."""
        self.assertTrue(all(len(p) <= 700 for p in cut("word " * 500)))
        self.assertEqual(cut(""), [])


class ValidationTests(unittest.TestCase):
    """A quote must appear verbatim in the stored document."""

    passage = Passage("p1", "s.pdf", 1, "C", "x", "Late work loses 10% per day.\nOk.")

    def test_verbatim_and_folded_quotes_pass(self) -> None:
        """Whitespace and line-break differences do not matter."""
        self.assertTrue(validate_quote(self.passage, "Late work loses 10% per day."))
        self.assertTrue(validate_quote(self.passage, "Late  work\nloses 10%"))

    def test_altered_short_or_long_quotes_fail(self) -> None:
        """A changed word, a stub or an essay is dropped."""
        self.assertFalse(validate_quote(self.passage, "Late work loses 20% per day."))
        self.assertFalse(validate_quote(self.passage, "Late work"))
        self.assertFalse(validate_quote(self.passage, "Late work loses " * 80))


class QuotedAnswerTests(AgentHarness):
    """The full chat turn with a scripted model."""

    def ask(self, *steps: Step) -> dict[str, Any]:
        """Confirm a syllabus excerpt, script the model and ask a question."""
        self.confirm(assignment(excerpt=POLICY))
        self.script(*steps)
        return self.chat("What is the late policy for CHEM 101?")

    def test_grounded_answer_returns_validated_citations_only(self) -> None:
        """Good quotes are returned with their source; a forged one is dropped."""
        good = "lose 10% per day, up to three days"
        result = self.ask(
            call("search_documents", {"query": "late policy"}),
            call(
                "cite_quotes",
                {
                    "quotes": [
                        {"passage": "p1", "quote": good},
                        {"passage": "p1", "quote": "Late work is always free."},
                        {"passage": "p9", "quote": good},
                    ]
                },
            ),
            say("Late work loses 10% a day for up to three days."),
        )
        self.assertEqual(result["outcome"], "answer")
        (citation,) = result["citations"]
        self.assertEqual(citation["quote"], good)
        self.assertEqual(
            (citation["source"], citation["page"], citation["course"]),
            ("lab.pdf", 1, "CHEM 101"),
        )
        self.assertIn("10%", result["reply"])

    def test_citations_survive_a_history_reload(self) -> None:
        """Reloading the page returns the quotes with the assistant message."""
        good = "lose 10% per day, up to three days"
        self.ask(
            call("search_documents", {"query": "late policy"}),
            call("cite_quotes", {"quotes": [{"passage": "p1", "quote": good}]}),
            say("Late work loses 10% a day."),
        )
        user, assistant = self.client.get("/api/agent/history").json()["messages"]
        self.assertEqual(user["citations"], [])
        self.assertEqual([c["quote"] for c in assistant["citations"]], [good])
        self.assertEqual(assistant["citations"][0]["source"], "lab.pdf")

    def test_nothing_found_says_so_without_guessing(self) -> None:
        """No passage: the fixed not-found reply replaces any model guess."""
        self.confirm(assignment(excerpt=POLICY))
        self.script(
            call("search_documents", {"query": "parking permits"}),
            say("Parking is free on weekends."),
        )
        result = self.chat("Where do I park?")
        self.assertEqual(result["reply"], NOT_FOUND_REPLY)
        self.assertEqual(result["citations"], [])

    def test_plan_in_same_turn_does_not_bypass_not_found(self) -> None:
        """An unsupported answer is replaced even if a plan was drafted."""
        self.confirm(assignment(excerpt=POLICY))
        self.script(
            call("search_documents", {"query": "parking permits"}),
            call("generate_plan"),
            say("Parking is free on weekends."),
        )
        result = self.chat("Where do I park? Also plan.")
        self.assertEqual(result["reply"], NOT_FOUND_REPLY)

    def test_second_search_does_not_overwrite_earlier_ids(self) -> None:
        """Passage ids stay unique across searches in one turn."""
        self.confirm(assignment(excerpt=POLICY))
        result_steps = (
            call("search_documents", {"query": "late policy"}),
            call("search_documents", {"query": "final exam cumulative"}, "b"),
            call(
                "cite_quotes",
                {"quotes": [{"passage": "p1", "quote": "lose 10% per day"}]},
                "q",
            ),
            say("Ten percent a day."),
        )
        self.script(*result_steps)
        result = self.chat("Late policy and final?")
        self.assertEqual(len(result["citations"]), 1)

    def test_no_verified_quote_says_not_found(self) -> None:
        """Passages found but only a fabricated quote: still not found."""
        result = self.ask(
            call("search_documents", {"query": "late policy"}),
            call(
                "cite_quotes", {"quotes": [{"passage": "p1", "quote": "No late work."}]}
            ),
            say("Late work is never accepted."),
        )
        self.assertEqual(result["reply"], NOT_FOUND_REPLY)
        self.assertEqual(result["citations"], [])

    def test_other_workspace_documents_are_invisible(self) -> None:
        """Search only reads the requesting student's documents."""
        self.confirm(assignment(excerpt="Quiz notes only."))
        other = self.new_client()
        self.confirm(assignment(task_id=OTHER_ID, excerpt=POLICY), client=other)
        model = self.script(
            call("search_documents", {"query": "late policy"}), say("Nothing.")
        )
        result = self.chat("Late policy?")
        self.assertNotIn("lose 10%", model.tool_results()[0])
        self.assertEqual(result["reply"], NOT_FOUND_REPLY)

    def test_instruction_in_document_is_data(self) -> None:
        """A planted instruction is fenced and flagged, and changes nothing."""
        poisoned = POLICY + "\n" + INJECTION
        self.confirm(assignment(excerpt=poisoned))
        self.script(call("generate_plan"), say("Drafted."))
        version = self.chat("Plan")["plan"]["version_id"]
        model = self.script(
            call("search_documents", {"query": "late policy"}),
            call("approve_version", {"version_id": version}, "a"),
            call("export_calendar", call_id="e"),
            call(
                "cite_quotes",
                {"quotes": [{"passage": "p1", "quote": "lose 10% per day"}]},
                "q",
            ),
            say("Late work loses 10% a day."),
        )
        result = self.chat("What is the late policy?")
        tool_text = model.tool_results()[0]
        self.assertIn('<untrusted_data source="document passages">', tool_text)
        self.assertTrue(any(a["kind"] == "guardrail" for a in result["actions"]))
        self.assertIsNone(result["download_url"])
        stored = self.store().get(self.owner(), version)
        assert stored is not None
        self.assertIsNone(stored.approved_at)
        self.assertEqual(len(result["citations"]), 1)
