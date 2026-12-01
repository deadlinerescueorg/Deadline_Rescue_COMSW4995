"""Offline tests for the real-model smoke check, using a scripted model."""

import json
import os
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import patch

from agent.llm import Message, ModelError, ModelErrorKind, ModelReply, ToolCall
from evaluation.smoke.run import end_to_end_turn, main, run, single_tool_call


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
        step = self.steps.pop(0)
        if isinstance(step, ModelError):
            raise step
        return step


def _call(name: str) -> ModelReply:
    return ModelReply("", (ToolCall("c1", name, "{}"),))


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

    def test_end_to_end_turn_restores_the_environment(self) -> None:
        """A scripted turn drafts a plan and leaves database settings untouched."""
        before = {k: os.environ.get(k) for k in ("DEADLINE_DB", "DEADLINE_PLAN_DB")}
        turn = end_to_end_turn(
            ScriptedModel("scripted", _call("generate_plan"), ModelReply("Done."))
        )
        self.assertEqual(turn["outcome"], "plan")
        self.assertEqual(turn["plan_status"], "feasible")
        self.assertEqual(len(turn["sessions"]), 6)
        self.assertEqual(turn["reply"], "Done.")
        self.assertEqual(
            {k: os.environ.get(k) for k in ("DEADLINE_DB", "DEADLINE_PLAN_DB")},
            before,
        )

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
            patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}),
            patch("sys.stderr"),
        ):
            self.assertEqual(main([]), 2)
        fake = {"chosen_model": "m", "single_tool_call": [], "end_to_end_turn": {}}
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}),
            patch("evaluation.smoke.run.run", return_value=fake) as runner,
        ):
            path = Path(folder) / "out.json"
            self.assertEqual(main(["--models", "m", "--output", str(path)]), 0)
            self.assertEqual(json.loads(path.read_text()), fake)
        self.assertEqual(runner.call_args.kwargs, {"commit": None})
