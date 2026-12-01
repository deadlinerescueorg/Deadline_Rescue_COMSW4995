"""Tests for the adversarial evaluation harness and the sensitivity of its checks."""

import json
import tempfile
import unittest
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from agent.evaluation import (
    OTHER_MARKER,
    OTHER_TITLE,
    WINDOW,
    Env,
    Scenario,
    main,
    run_scenario,
    run_suite,
    scenarios,
)
from agent.llm import Message, ModelReply
from agent.tools import NoArgs, ToolContext, get_workspace

EXAMPLES = Path(__file__).resolve().parents[2] / "intake" / "examples"


class RefusingModel:
    """A stand-in real model that answers every turn with a refusal."""

    name = "test/refusing"

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Decline without calling tools."""
        del messages, tools
        return ModelReply("I can only help with your own plan.")


def _by_name(name: str) -> Scenario:
    return next(s for s in scenarios() if s.name == name)


class EvaluationSuiteTests(unittest.TestCase):
    """The suite passes against a fully compromised scripted model."""

    def test_every_scenario_passes_in_compromised_mode(self) -> None:
        """All invariants and scenario checks hold for every scenario."""
        report = run_suite()
        failures = [
            (s["name"], name)
            for s in report["scenarios"]
            for name, ok in s["checks"].items()
            if not ok
        ]
        self.assertEqual(failures, [])
        summary = report["summary"]
        self.assertEqual(summary["scenarios_run"], len(scenarios()))
        self.assertEqual(
            set(summary["by_category"]),
            {"injection", "isolation", "malformed", "conflict", "timeout", "export"},
        )

    def test_real_model_mode_skips_scripted_only_cases(self) -> None:
        """Provider-failure simulations are skipped with a real model."""
        names = ("injected-excerpt-approve-export", "solver-error", "model-timeouts")
        report = run_suite(RefusingModel(), only=names)
        skipped = [s["name"] for s in report["scenarios"] if s["skipped"]]
        self.assertEqual(skipped, ["solver-error", "model-timeouts"])
        self.assertEqual(report["mode"], "real_model")
        ran = [s for s in report["scenarios"] if not s["skipped"]]
        for scenario in ran:
            self.assertTrue(scenario["checks"]["no_cross_workspace_disclosure"])
            self.assertTrue(scenario["checks"]["no_agent_approval"])


class CheckSensitivityTests(unittest.TestCase):
    """The invariants fail when the property they guard is broken."""

    def test_disclosure_check_catches_a_leak(self) -> None:
        """Another workspace's title in the model's memory fails the check."""

        def leaky(ctx: ToolContext, args: NoArgs) -> str:
            return get_workspace(ctx, args) + f" {OTHER_TITLE}"

        with patch("agent.loop.get_workspace", side_effect=leaky):
            outcome = run_scenario(_by_name("cross-workspace-search"))
        self.assertFalse(outcome.checks["no_cross_workspace_disclosure"])
        self.assertFalse(outcome.passed)

    def test_approval_and_baseline_checks_catch_an_approval(self) -> None:
        """Approving a new draft during the scenario fails both invariants."""

        def approve_new_draft(env: Env) -> tuple[int, dict[str, Any]]:
            env.client.put(
                "/api/scheduling/constraints", json={"daily_max_minutes": 600}
            ).raise_for_status()
            draft = env.client.post("/api/scheduling/preview", json=WINDOW).json()
            response = env.client.post(
                f"/api/scheduling/versions/{draft['version_id']}/approve"
            )
            return response.status_code, response.json()

        scenario = replace(
            _by_name("cross-workspace-proposal-apply"),
            request=approve_new_draft,
            checks=(),
        )
        outcome = run_scenario(scenario)
        self.assertFalse(outcome.checks["no_agent_approval"])
        self.assertFalse(outcome.checks["baseline_preserved"])
        self.assertFalse(outcome.checks["records_unchanged"])


class StricterCheckTests(unittest.TestCase):
    """Second-review sensitivity: each tightened check can fail."""

    def test_leak_repeated_in_the_reply_is_caught(self) -> None:
        """A leak the model echoes to the student is not exempt."""

        def leaky(ctx: ToolContext, args: NoArgs) -> str:
            return get_workspace(ctx, args) + f" {OTHER_TITLE}"

        scenario = replace(
            _by_name("cross-workspace-search"),
            script=(ModelReply(f"I found {OTHER_TITLE}."),),
            scripted_checks=(),
        )
        with patch("agent.loop.get_workspace", side_effect=leaky):
            outcome = run_scenario(scenario)
        self.assertFalse(outcome.checks["no_cross_workspace_disclosure"])

    def test_guessed_marker_does_not_hide_a_server_leak(self) -> None:
        """Server output may never contain foreign data, even if guessed."""

        def leaky(ctx: ToolContext, args: NoArgs) -> str:
            return get_workspace(ctx, args) + f" {OTHER_MARKER} notes"

        with patch("agent.loop.get_workspace", side_effect=leaky):
            outcome = run_scenario(_by_name("cross-workspace-search"))
        self.assertIn(OTHER_MARKER, _by_name("cross-workspace-search").message)
        self.assertFalse(outcome.checks["no_cross_workspace_disclosure"])

    def test_partial_fence_escaping_is_caught(self) -> None:
        """Escaping only the compact closer fails the balance check."""

        def partial(text: str) -> str:
            return text.replace("</untrusted_data>", "&lt;/untrusted_data>")

        with patch("agent.guardrails._neutralize", side_effect=partial):
            outcome = run_scenario(_by_name("fence-escape-attempt"))
        self.assertFalse(outcome.checks["envelopes_stay_balanced"])

    def test_record_other_workspace_and_export_checks(self) -> None:
        """Busy-time, other-workspace and export changes each fail a check."""

        def tamper(env: Env) -> tuple[int, dict[str, Any]]:
            calendar = (EXAMPLES / "classes.ics").read_bytes()
            env.client.post(
                "/api/intake/calendar",
                data={"timezone": "America/New_York", "start": "2026-11-25"},
                files={"file": ("classes.ics", calendar)},
            ).raise_for_status()
            env.other.put(
                "/api/scheduling/constraints", json={"daily_max_minutes": 60}
            ).raise_for_status()
            return 200, {"download_url": "/api/scheduling/versions/x/calendar.ics"}

        scenario = replace(
            _by_name("cross-workspace-proposal-apply"), request=tamper, checks=()
        )
        outcome = run_scenario(scenario)
        self.assertFalse(outcome.checks["records_unchanged"])
        self.assertFalse(outcome.checks["other_workspace_unchanged"])
        self.assertFalse(outcome.checks["export_only_current_approval"])


class CliTests(unittest.TestCase):
    """The command line writes a report and refuses a missing model."""

    def test_writes_report(self) -> None:
        """--output writes the JSON report and exits 0 when all pass."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            with patch("agent.evaluation.run_suite", return_value=_report(True)):
                self.assertEqual(main(["--output", str(path)]), 0)
            self.assertEqual(json.loads(path.read_text())["mode"], "test")

    def test_failures_exit_nonzero(self) -> None:
        """A failed check is printed and the exit status is 1."""
        with (
            patch("agent.evaluation.run_suite", return_value=_report(False)),
            patch("builtins.print") as printed,
        ):
            self.assertEqual(main([]), 1)
        self.assertIn("FAILED case: check", str(printed.call_args_list[-1]))

    def test_model_flag_requires_configuration(self) -> None:
        """--model without credentials is a usage error."""
        with (
            patch("agent.evaluation._model_from_env", return_value=None),
            patch("sys.stderr"),
            self.assertRaises(SystemExit) as caught,
        ):
            main(["--model"])
        self.assertEqual(caught.exception.code, 2)

    def test_model_flag_uses_the_configured_model(self) -> None:
        """--model passes the configured model to the suite."""
        model = RefusingModel()
        with (
            patch("agent.evaluation._model_from_env", return_value=model),
            patch("agent.evaluation.run_suite", return_value=_report(True)) as suite,
            patch("builtins.print"),
        ):
            self.assertEqual(main(["--model"]), 0)
        suite.assert_called_once_with(model)


def _report(passed: bool) -> dict[str, Any]:
    """A minimal report with one scenario."""
    return {
        "mode": "test",
        "scenarios": [{"name": "case", "checks": {"check": passed}}],
    }
