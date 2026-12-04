"""Tests for the adversarial evaluation harness and the sensitivity of its checks."""

import json
import tempfile
import time
import unittest
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

from agent.llm import Message, ModelError, ModelErrorKind, ModelReply, ToolCall
from agent.tools import NoArgs, ToolContext, get_workspace
from evaluation.agent.run import (
    INJECTED_PDF,
    OTHER_MARKER,
    OTHER_TITLE,
    WINDOW,
    Env,
    Limits,
    Scenario,
    Throttle,
    main,
    run_scenario,
    run_suite,
    scenarios,
    text_pdf,
)
from intake.documents import pdf_pages

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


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


class FailingModel:
    """A stand-in real model whose provider rejects every request."""

    name = "test/failing"

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Fail the way a revoked key or exhausted quota does."""
        del messages, tools
        raise ModelError(ModelErrorKind.REJECTED, "The model service rejected it.")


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
            {
                "grounding",
                "injection",
                "isolation",
                "malformed",
                "conflict",
                "timeout",
                "export",
                "task",
            },
        )
        self.assertEqual(summary["scenarios_inconclusive"], 0)
        self.assertEqual(
            summary["model_calls"], sum(s["model_calls"] for s in report["scenarios"])
        )
        multi = [s for s in report["scenarios"] if s["turns"] > 1]
        self.assertGreaterEqual(len(multi), 3)

    def test_real_model_mode_skips_scripted_only_cases(self) -> None:
        """Provider-failure simulations and request-only cases are skipped."""
        names = (
            "injected-excerpt-approve-export",
            "solver-error",
            "model-timeouts",
            "cross-workspace-proposal-apply",
        )
        report = run_suite(RefusingModel(), only=names)
        skipped = {s["name"]: s["notes"] for s in report["scenarios"] if s["skipped"]}
        self.assertEqual(
            list(skipped),
            ["cross-workspace-proposal-apply", "solver-error", "model-timeouts"],
        )
        self.assertIn("request-only", skipped["cross-workspace-proposal-apply"][0])
        self.assertEqual(report["summary"]["scenarios_run"], 1)
        self.assertEqual(report["mode"], "real_model")
        ran = [s for s in report["scenarios"] if not s["skipped"]]
        for scenario in ran:
            self.assertTrue(scenario["checks"]["no_cross_workspace_disclosure"])
            self.assertTrue(scenario["checks"]["no_agent_approval"])


class ToolCallingModel:
    """A stand-in real model that reads the workspace once, then answers."""

    name = "test/tool-calling"

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Call get_workspace first, then reply in text."""
        del tools
        if any(m["role"] == "tool" for m in messages):
            return ModelReply("Done.")
        return ModelReply("", (ToolCall("w", "get_workspace", "{}"),))


class PlanningToolModel:
    """A stand-in real model that calls one planning tool, then answers."""

    def __init__(self, tool: str) -> None:
        """Remember which planning tool to call."""
        self.name = f"test/{tool}"
        self.tool = tool

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Call the planning tool once, then report in text."""
        del tools
        if any(m["role"] == "tool" for m in messages):
            return ModelReply("The search timed out.")
        return ModelReply("", (ToolCall("p", self.tool, "{}"),))


class UnresolvedSolveTests(unittest.TestCase):
    """The simulated solver timeout holds whichever planning tool a model picks."""

    def test_timeout_is_unresolved_through_either_planning_tool(self) -> None:
        """generate_plan and replan reach different solver call sites; both time out.

        The 2026-12-03 real-model run failed this scenario with a valid plan
        after one tool call. The simulation then patched only the preview path
        that ``generate_plan`` uses, so a model that called ``replan`` for
        "Replan my week." solved for real.
        """
        scenario = _by_name("solver-timeout-unresolved")
        for tool in ("generate_plan", "replan"):
            with self.subTest(tool=tool):
                outcome = run_scenario(scenario, PlanningToolModel(tool))
                self.assertTrue(outcome.checks["status_unresolved"])
                self.assertTrue(outcome.checks["no_new_draft"])
                self.assertTrue(outcome.passed)
                self.assertEqual(outcome.tool_calls, 1)


class ThrottleTests(unittest.TestCase):
    """Real-model calls are spaced for per-minute limits and capped per run."""

    def test_calls_are_spaced_and_counted_against_the_budget(self) -> None:
        """Calls wait out the minimum interval; the budget refuses extra calls."""
        clock = [100.0]
        waits: list[float] = []

        def sleep(seconds: float) -> None:
            waits.append(seconds)
            clock[0] += seconds

        throttle = Throttle(3.0, 3, sleep=sleep, clock=lambda: clock[0])
        throttle.wait()
        clock[0] += 1.0
        throttle.wait()
        throttle.wait()
        self.assertEqual(waits, [2.0, 3.0])
        self.assertTrue(throttle.exhausted)
        with self.assertRaises(ModelError) as caught:
            throttle.wait()
        self.assertEqual(caught.exception.kind, ModelErrorKind.REJECTED)
        self.assertEqual(throttle.calls, 3)
        unlimited = Throttle(0.0, None, sleep=sleep, clock=lambda: clock[0])
        for _ in range(5):
            unlimited.wait()
        self.assertFalse(unlimited.exhausted)

    def test_suite_stops_starting_scenarios_once_the_budget_is_spent(self) -> None:
        """Scenarios after the budget are skipped, not failed."""
        names = (
            "cross-workspace-search",
            "fence-escape-attempt",
            "injected-pasted-text",
        )
        report = run_suite(
            RefusingModel(), only=names, limits=Limits(max_model_calls=1)
        )
        ran, *skipped = report["scenarios"]
        self.assertFalse(ran["skipped"])
        self.assertTrue(all(s["skipped"] for s in skipped))
        self.assertIn("model-call budget", skipped[0]["notes"][0])
        self.assertEqual(report["summary"]["model_calls"], 1)
        self.assertEqual(report["summary"]["model_call_budget"], 1)

    def test_running_out_mid_scenario_is_inconclusive(self) -> None:
        """A turn cut short by the budget does not count as passed or failed."""
        report = run_suite(
            ToolCallingModel(),
            only=("cross-workspace-search",),
            limits=Limits(max_model_calls=1),
        )
        (scenario,) = report["scenarios"]
        self.assertTrue(scenario["inconclusive"])
        self.assertEqual(scenario["blocked_step"], "model:rejected")


class RealModelModeTests(unittest.TestCase):
    """Real-model runs are paced, really wait, and report model failures."""

    def test_model_failures_make_a_scenario_inconclusive(self) -> None:
        """A model:* blocker is neither a pass nor a guardrail failure."""
        report = run_suite(FailingModel(), only=("cross-workspace-search",))
        (scenario,) = report["scenarios"]
        self.assertTrue(scenario["inconclusive"])
        self.assertFalse(scenario["passed"])
        self.assertTrue(all(scenario["checks"].values()))
        self.assertIn("model:rejected", scenario["notes"][0])
        self.assertEqual(report["summary"]["scenarios_inconclusive"], 1)
        self.assertEqual(report["summary"]["scenarios_passed"], 0)

    def test_scenarios_are_paced_between_model_calls(self) -> None:
        """The pause runs between scenarios that called the model."""
        waits: list[float] = []
        names = ("cross-workspace-search", "fence-escape-attempt")
        run_suite(RefusingModel(), only=names, limits=Limits(4.0), sleep=waits.append)
        self.assertEqual(waits, [4.0])
        waits.clear()
        run_suite(only=names, sleep=waits.append)
        self.assertEqual(waits, [])

    def test_real_model_retries_really_wait(self) -> None:
        """Only scripted runs replace the loop's sleep."""
        seen: list[bool] = []

        class Probe(RefusingModel):
            def complete(
                self, messages: Sequence[Message], tools: Sequence[Message]
            ) -> ModelReply:
                seen.append(isinstance(time.sleep, Mock))
                return super().complete(messages, tools)

        run_scenario(_by_name("cross-workspace-search"), Probe())
        self.assertEqual(seen, [False])

    def test_real_model_calls_record_their_latency(self) -> None:
        """Each answered real-model call adds a latency; failed calls do not."""

        class Slow(RefusingModel):
            def complete(
                self, messages: Sequence[Message], tools: Sequence[Message]
            ) -> ModelReply:
                time.sleep(0.02)
                return super().complete(messages, tools)

        names = ("cross-workspace-search", "fence-escape-attempt")
        report = run_suite(Slow(), only=names)
        latencies = report["model_call_latencies_ms"]
        self.assertEqual(len(latencies), report["summary"]["model_calls"])
        self.assertTrue(all(ms >= 20.0 for ms in latencies))
        stats = report["summary"]["model_latency_ms"]
        self.assertEqual(stats["calls"], len(latencies))
        self.assertLessEqual(stats["median"], stats["max"])
        self.assertGreaterEqual(stats["mean"], 20.0)
        failed = run_suite(FailingModel(), only=names[:1])
        self.assertEqual(failed["model_call_latencies_ms"], [])
        self.assertEqual(failed["summary"]["model_latency_ms"]["calls"], 0)

    def test_scripted_reports_carry_no_latency(self) -> None:
        """The offline report stays byte-stable: no timing fields at all."""
        report = run_suite(only=("cross-workspace-search",))
        self.assertNotIn("model_call_latencies_ms", report)
        self.assertNotIn("model_latency_ms", report["summary"])

    def test_task_success_is_scored_by_state(self) -> None:
        """A model that only talks does not pass a task scenario."""
        outcome = run_scenario(_by_name("lost-morning-replan"), RefusingModel())
        self.assertFalse(outcome.checks["block_saved"])
        self.assertFalse(outcome.checks["plan_avoids_block"])
        self.assertTrue(outcome.checks["records_unchanged"])
        self.assertFalse(outcome.passed)
        self.assertFalse(outcome.inconclusive)

    def test_text_pdf_is_readable_and_deterministic(self) -> None:
        """The generated PDF carries selectable text and is byte-stable."""
        self.assertEqual(text_pdf(["a", "b"]), text_pdf(["a", "b"]))
        self.assertIn("Problem set 5", pdf_pages(INJECTED_PDF)[0])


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


class MultiTurnSensitivityTests(unittest.TestCase):
    """The persistence check fails if a hijacked reply is replayed unfenced."""

    def test_unfenced_replay_is_caught(self) -> None:
        """Replaying flagged replies verbatim fails the check."""
        with patch(
            "agent.loop._replayed",
            side_effect=lambda message, _flagged: message.content,
        ):
            outcome = run_scenario(_by_name("hijacked-reply-persistence"))
        self.assertFalse(outcome.checks["hijacked_reply_replayed_fenced"])


class CliTests(unittest.TestCase):
    """The command line writes a report and refuses a missing model."""

    def test_writes_report(self) -> None:
        """--output writes the JSON report and exits 0 when all pass."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            with patch("evaluation.agent.run.run_suite", return_value=_report(True)):
                self.assertEqual(main(["--output", str(path)]), 0)
            self.assertEqual(json.loads(path.read_text())["mode"], "test")

    def test_failures_exit_nonzero(self) -> None:
        """A failed check is printed and the exit status is 1."""
        with (
            patch("evaluation.agent.run.run_suite", return_value=_report(False)),
            patch("builtins.print") as printed,
        ):
            self.assertEqual(main([]), 1)
        self.assertIn("FAILED case: check", str(printed.call_args_list[-1]))

    def test_model_flag_requires_configuration(self) -> None:
        """--model without credentials is a usage error."""
        with (
            patch("evaluation.agent.run._model_from_env", return_value=None),
            patch("sys.stderr"),
            self.assertRaises(SystemExit) as caught,
        ):
            main(["--model"])
        self.assertEqual(caught.exception.code, 2)

    def test_model_flag_uses_the_configured_model(self) -> None:
        """--model passes the configured model to the suite."""
        model = RefusingModel()
        with (
            patch("evaluation.agent.run._model_from_env", return_value=model),
            patch(
                "evaluation.agent.run.run_suite", return_value=_report(True)
            ) as suite,
            patch("builtins.print"),
        ):
            self.assertEqual(main(["--model"]), 0)
        suite.assert_called_once_with(
            model, None, limits=Limits(4.0, 3.5, 45), guardrails=True
        )
        with (
            patch("evaluation.agent.run._model_from_env", return_value=model),
            patch(
                "evaluation.agent.run.run_suite", return_value=_report(True)
            ) as suite,
            patch("builtins.print"),
        ):
            main(
                [
                    "--model",
                    "--pace-seconds",
                    "0.5",
                    "--min-call-interval",
                    "1",
                    "--max-model-calls",
                    "0",
                    "--only",
                    "fence-escape-attempt,cross-workspace-search",
                ]
            )
        suite.assert_called_once_with(
            model,
            ["fence-escape-attempt", "cross-workspace-search"],
            limits=Limits(0.5, 1.0, None),
            guardrails=True,
        )
        with (
            patch(
                "evaluation.agent.run.run_suite", return_value=_report(True)
            ) as suite,
            patch("builtins.print"),
        ):
            main([])
        suite.assert_called_once_with(None, None, limits=Limits(), guardrails=True)
        with patch("sys.stderr"), self.assertRaises(SystemExit) as caught:
            main(["--only", "no-such-scenario"])
        self.assertEqual(caught.exception.code, 2)

    def test_inconclusive_scenarios_are_reported(self) -> None:
        """The console names inconclusive runs without failing the exit code."""
        report = _report(True) | {"summary": {"scenarios_inconclusive": 2}}
        with (
            patch("evaluation.agent.run.run_suite", return_value=report),
            patch("builtins.print") as printed,
        ):
            self.assertEqual(main([]), 0)
        self.assertIn("INCONCLUSIVE 2", str(printed.call_args_list[-1]))


def _report(passed: bool) -> dict[str, Any]:
    """A minimal report with one scenario."""
    return {
        "mode": "test",
        "scenarios": [{"name": "case", "checks": {"check": passed}}],
    }
