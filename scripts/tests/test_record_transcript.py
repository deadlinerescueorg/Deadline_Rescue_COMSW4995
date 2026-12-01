"""Tests for the transcript recorder's dry-run path and credential checks.

The dry run drives the real app with a scripted stand-in model, so these
tests also check that the fixed scenario still works end to end: a draft,
an applied blocked-time proposal that moves sessions, logged progress, a
refused export before approval and an offered download after it.
"""

import io
import json
import os
import tempfile
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import httpx2

from agent.llm import Message, ModelReply, ToolCall
from scripts import record_transcript
from scripts.record_transcript import (
    LAB_ID,
    Recorder,
    ScriptedModel,
    _isolated_app,
    _plan_lines,
    _quote,
    default_output,
    main,
    record,
)

NO_CREDENTIALS = {"OPENROUTER_API_KEY": "", "DEADLINE_AGENT_MODEL": ""}


class Replay:
    """A minimal model that replays a fixed list of replies."""

    name = "test/replay"

    def __init__(self, *replies: ModelReply) -> None:
        """Queue the replies."""
        self.replies = list(replies)

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Return the next reply, or a closing note."""
        del messages, tools
        return self.replies.pop(0) if self.replies else ModelReply("done")


def progress(minutes: int) -> ModelReply:
    """A reply proposing logged work on the lab report."""
    arguments = json.dumps({"task_id": LAB_ID, "minutes": minutes})
    return ModelReply("", (ToolCall(f"p{minutes}", "propose_progress", arguments),))


def estimate(total_minutes: int) -> ModelReply:
    """A reply proposing a new total estimate for the lab report."""
    arguments = json.dumps({"task_id": LAB_ID, "total_minutes": total_minutes})
    return ModelReply("", (ToolCall("e1", "propose_task_update", arguments),))


class DryRunTests(unittest.TestCase):
    """The scripted scenario against the real app."""

    def test_dry_run_records_the_full_scenario(self) -> None:
        """Every scenario step appears with the app's real results."""
        transcript = record(ScriptedModel(), dry_run=True)
        self.assertIn("**Scripted dry run.**", transcript)
        self.assertIn("Model: `scripted/dry-run`", transcript)
        for turn in range(1, 6):
            self.assertIn(f"## Turn {turn}", transcript)
        self.assertIn("2 busy intervals", transcript)
        self.assertIn("Plan: status `feasible`", transcript)
        self.assertIn("6 moved", transcript)
        self.assertIn("overlaps busy or blocked time", transcript)
        self.assertIn("Log 60 completed minutes on Lab report 4", transcript)
        self.assertIn(
            "Tool `export_calendar` (error): No plan is approved yet", transcript
        )
        self.assertIn("**Student clicks Approve plan:** approved", transcript)
        self.assertIn("Download offered: `/api/scheduling/versions/", transcript)
        self.assertTrue(transcript.endswith("\n"))

    def test_dry_run_prints_to_stdout_and_ignores_identity_proxy(self) -> None:
        """No credentials are needed; a configured proxy header is bypassed."""
        out = io.StringIO()
        environment = NO_CREDENTIALS | {"DEADLINE_IDENTITY_HEADER": "X-User"}
        with patch.dict(os.environ, environment), redirect_stdout(out):
            self.assertEqual(main(["--dry-run"]), 0)
        # With the header honored, every request would answer 401 and raise.
        self.assertIn("# Deadline Rescue chat transcript", out.getvalue())

    def test_dry_run_keeps_its_workspace_with_secure_cookies(self) -> None:
        """``COOKIE_SECURE=1`` from a sourced .env does not drop the workspace."""
        with patch.dict(os.environ, {"COOKIE_SECURE": "1"}):
            transcript = record(ScriptedModel(), dry_run=True)
            self.assertEqual(os.environ["COOKIE_SECURE"], "1")
        # These steps need the workspace seeded in the first request.
        self.assertIn("6 moved", transcript)
        self.assertIn("Log 60 completed minutes on Lab report 4", transcript)
        self.assertIn("**Student clicks Approve plan:** approved", transcript)

    def test_dry_run_writes_the_requested_file(self) -> None:
        """``--output`` writes Markdown, creating parent folders."""
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "nested" / "dry.md"
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["--dry-run", "--output", str(target)]), 0)
            self.assertIn("## Turn 5", target.read_text(encoding="utf-8"))

    def test_nothing_pending_and_nothing_to_approve(self) -> None:
        """Clicks with nothing to act on are recorded, not errors."""
        with _isolated_app(Replay()) as client:
            recorder = Recorder(client)
            recorder.apply_pending()
            recorder.approve()
        text = "\n".join(recorder.lines)
        self.assertIn("nothing is pending", text)
        self.assertIn("no draft to approve", text)

    def test_rejected_apply_and_stale_approval_are_recorded(self) -> None:
        """A proposal that no longer fits and an unknown draft show HTTP errors."""
        # Once 180 minutes are logged, a 120-minute total is below the work
        # already done, so applying the second proposal is rejected.
        with _isolated_app(Replay(progress(180), estimate(120))) as client:
            recorder = Recorder(client)
            recorder.seed()
            recorder.chat("I finished the whole lab report.")
            recorder.apply_pending()
            recorder.latest_draft = "0" * 32
            recorder.approve()
        text = "\n".join(recorder.lines)
        self.assertIn("Rejected (HTTP 409)", text)
        self.assertIn("**Student clicks Approve plan:** HTTP 404", text)

    def test_plain_text_error_bodies_are_recorded(self) -> None:
        """An error page that is not JSON is quoted as text, not a crash."""
        crash = httpx2.Response(500, text="Internal Server Error")
        with _isolated_app(Replay(progress(60))) as client:
            recorder = Recorder(client)
            recorder.seed()
            recorder.chat("I did an hour on the lab report.")
            recorder.latest_draft = "0" * 32
            with patch.object(client, "post", return_value=crash):
                recorder.apply_pending()
                recorder.approve()
        text = "\n".join(recorder.lines)
        self.assertIn("Rejected (HTTP 500): Internal Server Error", text)
        self.assertIn(
            "**Student clicks Approve plan:** HTTP 500: Internal Server Error", text
        )

    def test_server_errors_stop_the_recording(self) -> None:
        """A failed request raises with the server's message."""
        with (
            _isolated_app(Replay()) as client,
            self.assertRaisesRegex(RuntimeError, "Chat turn 1 failed: HTTP 422"),
        ):
            Recorder(client).chat(" ")


class PlanSummaryTests(unittest.TestCase):
    """Plan summaries for results without a saved draft."""

    def test_infeasible_result_says_no_draft_was_saved(self) -> None:
        """An infeasible preview has no version, so no draft is named."""
        plan = {"result": {"status": "infeasible", "sessions": []}, "version_id": None}
        (line,) = _plan_lines(plan, None)
        self.assertIn("status `infeasible`, 0 study blocks, no draft saved", line)


class QuoteTests(unittest.TestCase):
    """Model replies are quoted as Markdown that passes markdownlint."""

    def test_lists_get_a_blank_quote_line_before_and_after(self) -> None:
        """A list right after or before a paragraph is separated by ">"."""
        text = "**Summary**\n- one\n- two\nAfter.\n1. first\n2. second"
        self.assertEqual(
            _quote(text),
            "> **Summary**\n>\n> - one\n> - two\n>\n> After.\n>\n"
            "> 1. first\n> 2. second",
        )

    def test_fenced_code_is_left_as_written(self) -> None:
        """Lines inside a code fence are quoted without separators."""
        text = "Run:\n```\nbefore\n- item\nafter\n```\nDone."
        self.assertEqual(
            _quote(text),
            "> Run:\n> ```\n> before\n> - item\n> after\n> ```\n> Done.",
        )

    def test_continuation_and_blank_lines_are_kept(self) -> None:
        """Indented list continuations stay in the list; blanks stay blank."""
        text = "Intro\n\n- item\n  more\n\nEnd"
        self.assertEqual(_quote(text), "> Intro\n>\n> - item\n>   more\n>\n> End")


class RealModelTests(unittest.TestCase):
    """Credential handling for real-model runs (no network is used)."""

    def test_refuses_without_credentials(self) -> None:
        """Without OpenRouter settings the script exits 2 and explains why."""
        err = io.StringIO()
        with patch.dict(os.environ, NO_CREDENTIALS), redirect_stderr(err):
            self.assertEqual(main([]), 2)
        self.assertIn("OPENROUTER_API_KEY", err.getvalue())

    def test_real_run_writes_the_default_dated_file(self) -> None:
        """A configured model writes evaluation/transcripts/<date>-<model>.md."""
        with tempfile.TemporaryDirectory() as folder:
            with (
                patch.object(record_transcript, "TRANSCRIPTS", Path(folder)),
                patch.object(
                    record_transcript, "model_from_env", return_value=ScriptedModel()
                ),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main([]), 0)
            (written,) = Path(folder).iterdir()
            self.assertRegex(written.name, r"^\d{4}-\d{2}-\d{2}-scripted-dry-run\.md$")
            text = written.read_text(encoding="utf-8")
        self.assertIn("Real-model run through OpenRouter", text)
        self.assertIn("record_transcript`", text)

    def test_default_output_slugifies_the_model_id(self) -> None:
        """Model IDs with slashes and colons become safe file names."""
        path = default_output("Vendor/Model-7B:free", datetime(2026, 12, 9, tzinfo=UTC))
        self.assertEqual(path.name, "2026-12-09-vendor-model-7b-free.md")
        self.assertEqual(path.parent.parts[-2:], ("evaluation", "transcripts"))
        self.assertTrue((path.parent / "README.md").is_file())
        self.assertEqual(
            default_output(":::", datetime(2026, 12, 9, tzinfo=UTC)).name[11:],
            "model.md",
        )
