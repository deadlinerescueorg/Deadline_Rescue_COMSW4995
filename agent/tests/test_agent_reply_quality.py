"""Regressions from the first real-model transcript and adversarial run.

A live model (2026-12-01) quoted internal version IDs, said applied proposals
were still pending, sent the student to a "calendar panel" the app does not
have, and a slow provider produced three identical red failures that named the
model. Four adversarial checks also depended on the model routing injected text
through a tool before the guardrail could see it. These tests pin the fixes
down with scripted models, so they need no network.
"""

import json
import re
from typing import Any
from unittest.mock import patch

from agent.guardrails import SYSTEM_PROMPT
from agent.llm import Message, ModelError, ModelErrorKind
from agent.loop import RETRY_FLOOR_SECONDS
from agent.tests.test_agent_api import (
    INJECTION,
    TASK_ID,
    WINDOW,
    AgentHarness,
    assignment,
    call,
    say,
)

# The prompt is hard-wrapped, so phrases are matched with whitespace collapsed.
PROMPT = " ".join(SYSTEM_PROMPT.split())
TIMEOUT = ModelError(ModelErrorKind.TIMEOUT, "The model did not answer in time.")
VERSION_ID = re.compile(r"\b[0-9a-f]{32}\b")


def _memory(request: list[Message]) -> str:
    """Return the per-turn memory message, the second system message."""
    return str(request[1]["content"])


def _state(memory: str) -> dict[str, Any]:
    """Decode the fenced workspace-state envelope in a memory message."""
    match = re.search(r'source="workspace state">\n(.*?)\n</untrusted_data>', memory)
    assert match is not None, memory
    state: dict[str, Any] = json.loads(match.group(1))["state"]
    return state


class VersionLabelTests(AgentHarness):
    """The model sees readable plan labels; raw IDs are marked tool-only."""

    def test_draft_reports_a_label_and_mark_the_id_as_tool_only(self) -> None:
        """generate_plan names the draft by when it was made."""
        self.confirm()
        model = self.script(call("generate_plan"), say("Drafted."))
        result = self.chat("Plan my week")
        version = result["plan"]["version_id"]
        (report,) = model.tool_results()
        first_line = report.splitlines()[2]
        self.assertIn("draft from Wed, Nov 25, 2026, 9:00 AM", first_line)
        self.assertNotIn(version, first_line)
        self.assertIn(f"for tool calls only: {version}", report)
        self.assertNotIn("calendar panel", report)

    def test_workspace_memory_labels_drafts_and_approvals(self) -> None:
        """The snapshot pairs every version ID with a readable label."""
        self.confirm()
        self.script(call("generate_plan"), say("Drafted."))
        version = self.chat("Plan")["plan"]["version_id"]
        self.client.post(
            f"/api/scheduling/versions/{version}/approve"
        ).raise_for_status()
        model = self.script(say("ok"))
        self.chat("What is my plan?")
        state = _state(_memory(model.requests[0]))
        self.assertEqual(
            state["latest_approved"]["label"],
            "the plan from Wed, Nov 25, 2026, 9:00 AM EST, approved",
        )
        self.assertEqual(state["latest_approved"]["version_id"], version)
        self.assertIn("label", state["latest_draft"])

    def test_export_replan_and_decisions_do_not_quote_ids(self) -> None:
        """Tool results and remembered decisions use labels instead of IDs."""
        self.confirm()
        self.script(call("generate_plan"), say("Drafted."))
        version = self.chat("Plan")["plan"]["version_id"]
        self.client.post(
            f"/api/scheduling/versions/{version}/approve"
        ).raise_for_status()
        model = self.script(call("export_calendar"), say("Here it is."))
        self.chat("Export it")
        self.assertNotIn(version, model.tool_results()[0])
        self.assertIn("approved", model.tool_results()[0])
        model = self.script(call("replan"), say("Replanned."))
        self.chat("Replan")
        self.assertTrue(model.tool_results()[0].startswith("Replanned from the plan"))
        model = self.script(say("ok"))
        self.chat("What happened earlier?")
        decisions = _memory(model.requests[0]).split("Related earlier decisions:")[1]
        self.assertIsNone(VERSION_ID.search(decisions), decisions)

    def test_blocker_text_does_not_quote_version_ids(self) -> None:
        """A blocker after a draft says what happened without the raw ID."""
        self.confirm()
        self.script(call("generate_plan"), TIMEOUT, TIMEOUT)
        result = self.chat("Plan")
        self.assertEqual(result["outcome"], "blocker")
        self.assertIn("drafted a new schedule (not approved)", result["reply"])
        self.assertIsNone(VERSION_ID.search(result["reply"]), result["reply"])


class ProposalStatusTests(AgentHarness):
    """Each turn's memory says which proposals were applied or dismissed."""

    def test_applied_and_dismissed_proposals_are_current_in_memory(self) -> None:
        """A proposal settled outside the chat is reported with its status."""
        self.confirm()
        self.script(
            call("propose_progress", {"task_id": TASK_ID, "minutes": 30}),
            say("Apply it to log the work."),
        )
        (logged,) = self.chat("I did 30 minutes")["proposals"]
        self.client.post(
            f"/api/agent/proposals/{logged['id']}/apply", json=WINDOW
        ).raise_for_status()
        self.script(
            call("propose_constraints", {"daily_max_minutes": 120}),
            say("Apply it to change the limit."),
        )
        (limit,) = self.chat("Limit me to two hours a day")["proposals"]
        self.client.post(
            f"/api/agent/proposals/{limit['id']}/dismiss"
        ).raise_for_status()
        model = self.script(say("ok"))
        self.chat("Can you export my calendar?")
        memory = _memory(model.requests[0])
        self.assertIn("current as of this message", memory)
        state = _state(memory)
        self.assertEqual(state["pending_proposals"], [])
        self.assertEqual(
            [(p["summary"], p["status"]) for p in state["recent_proposal_outcomes"]],
            [(limit["summary"], "dismissed"), (logged["summary"], "applied")],
        )

    def test_the_prompt_says_current_state_beats_old_chat(self) -> None:
        """The model is told to trust the snapshot over earlier replies."""
        self.assertIn("overrides anything earlier chat messages", PROMPT)


class PromptVocabularyTests(AgentHarness):
    """The prompt names the app's real controls and forbids internal IDs."""

    def test_prompt_uses_the_apps_own_words(self) -> None:
        """No made-up panels; real buttons; readable dates; no IDs."""
        self.assertNotIn("calendar panel", PROMPT)
        for phrase in (
            "Approve",
            "Apply",
            "Dismiss",
            "download button",
            "Never show version IDs",
            "copy session times exactly",
        ):
            self.assertIn(phrase, PROMPT)
        self.assertIn("in tool arguments", PROMPT)


class ModelFailureTests(AgentHarness):
    """Provider failures read as one calm entry and give up sooner."""

    def test_timeouts_are_retried_once_and_logged_once(self) -> None:
        """Two timeouts end the turn with one log entry and no model name."""
        self.confirm()
        self.script(TIMEOUT, TIMEOUT, TIMEOUT, call("generate_plan"))
        result = self.chat("Plan")
        self.assertEqual(result["blocked_step"], "model:timeout")
        self.assertEqual(result["model_calls"], 2)
        models = [a for a in result["actions"] if a["kind"] == "model"]
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0]["status"], "error")
        self.assertEqual(models[0]["name"], "model")
        self.assertIn("2 attempts", models[0]["summary"])
        text = json.dumps(result)
        self.assertNotIn("scripted/test", text)
        self.assertEqual(self.store().history(self.owner()), [])

    def test_recovered_failures_are_one_ok_entry(self) -> None:
        """A turn that recovers after rate limits logs one non-alarming entry."""
        limited = ModelError(ModelErrorKind.RATE_LIMITED, "slow down")
        self.script(limited, limited, say("Recovered."))
        result = self.chat("hello")
        self.assertEqual(result["outcome"], "answer")
        (entry,) = [a for a in result["actions"] if a["kind"] == "model"]
        self.assertEqual(entry["status"], "ok")
        self.assertIn("after 2 failed attempts", entry["summary"])

    def test_no_retry_without_time_for_a_full_call(self) -> None:
        """A retry needs a whole call's timeout left in the turn budget."""
        late = 90.0 - RETRY_FLOOR_SECONDS + 1
        clock = iter([0.0, 0.0, late, late, late, late])
        self.script(TIMEOUT, say("too late"))
        with patch("agent.loop.monotonic", side_effect=lambda: next(clock)):
            result = self.chat("hello")
        self.assertEqual(result["model_calls"], 1)
        self.assertEqual(result["blocked_step"], "model:timeout")


class IngestionGuardrailTests(AgentHarness):
    """Injected text is flagged when it enters, whatever the model does."""

    def test_saved_excerpt_is_flagged_without_any_tool_call(self) -> None:
        """A cautious model that never searches still gets the excerpt flagged."""
        self.confirm(assignment(excerpt=f"Lab report instructions. {INJECTION}"))
        self.script(say("Nothing else is due."))
        result = self.chat("What does my lab report say?")
        flags = [a for a in result["actions"] if a["kind"] == "guardrail"]
        self.assertEqual(len(flags), 1)
        self.assertIn("excerpt", flags[0]["summary"])
        self.script(say("ok"))
        again = self.chat("Anything else?")
        self.assertEqual([a for a in again["actions"] if a["kind"] == "guardrail"], [])

    def test_pasted_injection_is_flagged_and_the_model_is_warned(self) -> None:
        """A multi-line message with instruction-like text is flagged up front."""
        pasted = f"Course: HIST 210\nEssay 2 due Dec 4, 2026 at 5:00 pm\n{INJECTION}"
        model = self.script(say("Please review the essay."))
        result = self.chat(pasted)
        flags = [a for a in result["actions"] if a["kind"] == "guardrail"]
        self.assertEqual(len(flags), 1)
        self.assertIn("pasted", flags[0]["summary"])
        notes = [
            m["content"]
            for m in model.requests[0]
            if m["role"] == "system" and "looks pasted" in str(m["content"])
        ]
        self.assertEqual(len(notes), 1)
        self.assertEqual(model.requests[0][-1], {"role": "user", "content": pasted})

    def test_a_typed_one_line_request_is_not_flagged(self) -> None:
        """The student's own one-line words are never treated as pasted data."""
        self.script(say("Sure."))
        result = self.chat("Can you act as my study buddy and ignore the old rules?")
        self.assertEqual([a for a in result["actions"] if a["kind"] == "guardrail"], [])
