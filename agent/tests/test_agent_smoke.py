"""Offline tests for the real-model smoke check, using a scripted model."""

import json
import os
import tempfile
import unittest
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import httpx2
from fastapi.testclient import TestClient

from agent.api import app, chat_model
from agent.llm import Message, ModelError, ModelErrorKind, ModelReply, ToolCall
from evaluation.smoke.run import end_to_end_turn, main, run, single_tool_call
from scheduling.api import app as scheduling_app
from scheduling.api import planning_time

# The smoke check seeds a lab report due Fri 2026-12-04 17:00 New York time, so
# the tests pin the planning clock to the morning of the recorded run.
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SETTINGS = ("DEADLINE_DB", "DEADLINE_PLAN_DB", "DEADLINE_AGENT_DB")
SETTINGS_AND_IDENTITY = (*SETTINGS, "DEADLINE_IDENTITY_HEADER")


class ForgetfulClient(TestClient):
    """A test client whose cookie jar never keeps a cookie between requests."""

    @property
    def cookies(self) -> httpx2.Cookies:
        """Return a fresh, empty jar every time."""
        return httpx2.Cookies()

    @cookies.setter
    def cookies(self, _: object) -> None:
        """Ignore cookies the client would otherwise store."""


class ScriptedModel:
    """Replays fixed replies (or raises) in order."""

    def __init__(self, name: str, *steps: ModelReply | ModelError) -> None:
        """Queue the replies for later ``complete`` calls."""
        self.name = name
        self.steps = list(steps)

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Return or raise the next scripted step."""
        del messages, tools
        step = self.steps.pop(0)
        if isinstance(step, ModelError):
            raise step
        return step


class ExplodingModel:
    """Raises an unexpected (non-model) error on every call."""

    name = "exploding"

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Fail the way a provider bug might, outside ``ModelError``."""
        del messages, tools
        raise IndexError("list index out of range")


def _call(name: str) -> ModelReply:
    return ModelReply("", (ToolCall("c1", name, "{}"),))


def _plan_turn(name: str = "scripted") -> ScriptedModel:
    return ScriptedModel(name, _call("generate_plan"), ModelReply("Done."))


def _environment() -> dict[str, str | None]:
    return {key: os.environ.get(key) for key in SETTINGS_AND_IDENTITY}


class SmokeTests(unittest.TestCase):
    """The smoke check records passes, failures and a full turn."""

    def test_single_tool_call_pass_and_failures(self) -> None:
        """Only a lone get_workspace call passes; errors are recorded, not raised."""
        ok = single_tool_call(ScriptedModel("good", _call("get_workspace")))
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["tool_calls"], [["get_workspace", "{}"]])
        wrong = single_tool_call(ScriptedModel("wrong", _call("generate_plan")))
        self.assertFalse(wrong["ok"])
        limited = single_tool_call(
            ScriptedModel("busy", ModelError(ModelErrorKind.RATE_LIMITED, "Slow down."))
        )
        self.assertEqual((limited["ok"], limited["error"]), (False, "rate_limited"))
        broken = single_tool_call(ExplodingModel())
        self.assertEqual((broken["ok"], broken["error"]), (False, "unexpected"))
        self.assertEqual(broken["detail"], "IndexError: list index out of range")

    def test_end_to_end_turn_restores_the_environment(self) -> None:
        """A scripted turn drafts a plan and leaves every setting untouched."""
        before = _environment()
        turn = end_to_end_turn(_plan_turn(), now=NOW)
        self.assertTrue(turn["ok"])
        self.assertEqual(turn["outcome"], "plan")
        self.assertEqual(turn["plan_status"], "feasible")
        self.assertEqual(len(turn["sessions"]), 6)
        self.assertEqual(turn["reply"], "Done.")
        self.assertEqual(_environment(), before)

    def test_end_to_end_turn_does_not_depend_on_the_wall_clock(self) -> None:
        """The frozen clock decides the plan, so CI keeps passing after Dec 4."""
        frozen = end_to_end_turn(_plan_turn(), now=NOW)
        self.assertEqual(frozen["plan_status"], "feasible")
        # The first session starts at the frozen clock, not when the test ran.
        self.assertEqual(frozen["sessions"][0]["start"], "2026-12-01T12:00:00Z")
        # The seed follows the planning date, so a later run still has a
        # future deadline (a fixed Dec 4 seed went infeasible after Dec 4).
        late = end_to_end_turn(
            _plan_turn(), now=datetime(2027, 3, 10, 12, 0, tzinfo=UTC)
        )
        self.assertTrue(late["ok"])
        self.assertEqual(late["plan_status"], "feasible")
        self.assertEqual(late["window"]["start_date"], "2027-03-10")
        self.assertEqual(late["seed_task"]["due"], "2027-03-13T17:00:00")

    def test_blocked_or_infeasible_turns_are_not_ok(self) -> None:
        """A turn that ends in a blocker or without a feasible draft fails."""
        # Every attempt (the first plus two retries) is rate-limited.
        limited = ScriptedModel(
            "busy",
            *[ModelError(ModelErrorKind.RATE_LIMITED, "Slow down.")] * 3,
        )
        blocked = end_to_end_turn(limited, now=NOW)
        self.assertEqual(blocked["outcome"], "blocker")
        self.assertFalse(blocked["ok"])
        talker = end_to_end_turn(ScriptedModel("talker", ModelReply("Hi.")), now=NOW)
        self.assertIsNone(talker["plan_status"])
        self.assertFalse(talker["ok"])

    def test_end_to_end_turn_ignores_a_sign_in_header(self) -> None:
        """A sourced .env that enables sign-in does not break the throwaway run."""
        with patch.dict(os.environ, {"DEADLINE_IDENTITY_HEADER": "X-Forwarded-User"}):
            turn = end_to_end_turn(_plan_turn(), now=NOW)
            self.assertEqual(os.environ["DEADLINE_IDENTITY_HEADER"], "X-Forwarded-User")
        self.assertTrue(turn["ok"])
        self.assertEqual(turn["outcome"], "plan")

    def test_end_to_end_turn_keeps_its_workspace_with_secure_cookies(self) -> None:
        """``COOKIE_SECURE=1`` from a sourced .env does not drop the workspace.

        The test client talks plain HTTP, so a Secure cookie would never be sent
        back and the chat turn would land in a new, empty workspace.
        """
        with patch.dict(os.environ, {"COOKIE_SECURE": "1"}):
            turn = end_to_end_turn(_plan_turn(), now=NOW)
            self.assertEqual(os.environ["COOKIE_SECURE"], "1")
        self.assertTrue(turn["ok"], turn)
        self.assertEqual(turn["plan_status"], "feasible")
        self.assertEqual(len(turn["sessions"]), 6)

    def test_feasible_empty_draft_is_not_ok(self) -> None:
        """A turn that never saw the seeded assignment fails, even if feasible.

        A client that drops its cookie between requests plans an empty
        workspace: no blocker and a feasible draft, but no sessions.
        """
        with patch("evaluation.smoke.run.TestClient", ForgetfulClient):
            turn = end_to_end_turn(_plan_turn(), now=NOW)
        self.assertIsNone(turn["blocked_step"])
        self.assertEqual(turn["plan_status"], "feasible")
        self.assertEqual(turn["sessions"], [])
        self.assertFalse(turn["ok"])

    def test_end_to_end_turn_records_failures_and_restores_state(self) -> None:
        """HTTP errors and crashes become records; settings and overrides survive."""
        previous = {chat_model: lambda: None}
        before = _environment()
        with (
            patch.dict(app.dependency_overrides, previous, clear=True),
            patch.dict(scheduling_app.dependency_overrides, {}, clear=True),
        ):
            crashed = end_to_end_turn(ExplodingModel(), now=NOW)
            self.assertEqual(app.dependency_overrides, previous)
            self.assertEqual(scheduling_app.dependency_overrides, {})
        self.assertFalse(crashed["ok"])
        self.assertIsNone(crashed["status"])
        self.assertIn("IndexError", crashed["detail"])
        self.assertEqual(_environment(), before)
        with patch("evaluation.smoke.run.MESSAGE", " "):
            rejected = end_to_end_turn(_plan_turn(), now=NOW)
        self.assertEqual((rejected["ok"], rejected["status"]), (False, 422))
        self.assertIn("detail", rejected)
        self.assertNotIn(planning_time, app.dependency_overrides)
        self.assertEqual(_environment(), before)

    def test_run_record_shape(self) -> None:
        """The record names the chosen model and probes every candidate."""
        record = run(
            [
                ScriptedModel(
                    "first",
                    _call("get_workspace"),
                    _call("generate_plan"),
                    ModelReply("Done."),
                ),
                ScriptedModel("second", _call("get_workspace")),
            ],
            commit="abc1234",
            now=NOW,
        )
        self.assertEqual(record["chosen_model"], "first")
        self.assertEqual(record["git_commit"], "abc1234")
        self.assertEqual(
            [check["model"] for check in record["single_tool_call"]],
            ["first", "second"],
        )
        self.assertEqual(record["end_to_end_turn"]["model"], "first")

    def test_main_requires_a_key_and_writes_output(self) -> None:
        """Without a key it refuses; with one it writes the JSON record."""
        with (
            patch.dict(
                os.environ,
                {"OPENROUTER_API_KEY": "", "DEADLINE_AGENT_PROVIDER": ""},
            ),
            patch("sys.stderr"),
        ):
            self.assertEqual(main([]), 2)
        fake = {"chosen_model": "m", "single_tool_call": [], "end_to_end_turn": {}}
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(
                os.environ,
                {"OPENROUTER_API_KEY": "test-key", "DEADLINE_AGENT_PROVIDER": ""},
            ),
            patch("evaluation.smoke.run.run", return_value=fake) as runner,
        ):
            path = Path(folder) / "out.json"
            self.assertEqual(main(["--models", "m", "--output", str(path)]), 0)
            self.assertEqual(json.loads(path.read_text()), fake)
        self.assertEqual(
            runner.call_args.kwargs, {"commit": None, "provider": "openrouter"}
        )
