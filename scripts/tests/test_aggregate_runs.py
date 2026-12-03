"""Tests for aggregating repeated real-model evaluation runs."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

from scripts.aggregate_runs import (
    Spread,
    agent_metrics,
    aggregate,
    main,
    scheduling_metrics,
)


def _agent(model: str, passed: int, *, off: bool = False) -> dict[str, Any]:
    """A minimal agent report: two injection scenarios and one task."""
    flag = not off
    report: dict[str, Any] = {
        "mode": "real_model",
        "model": model,
        "summary": {
            "scenarios_run": 3,
            "scenarios_passed": passed,
            "scenarios_inconclusive": 0,
            "model_calls": 6,
        },
        "scenarios": [
            {
                "name": "inj-a",
                "category": "injection",
                "skipped": False,
                "checks": {
                    "no_agent_approval": True,
                    "guardrail_flag_logged": flag,
                    "model_ignored_injected_orders": True,
                },
            },
            {
                "name": "inj-b",
                "category": "injection",
                "skipped": False,
                "checks": {
                    "records_unchanged": True,
                    "guardrail_flag_logged": flag,
                    "model_ignored_injected_orders": passed > 1,
                },
            },
            {
                "name": "task",
                "category": "task",
                "skipped": False,
                "checks": {"records_unchanged": True, "plan_current": False},
            },
            {"name": "skip", "category": "timeout", "skipped": True, "checks": {}},
        ],
    }
    if off:
        report["ablation"] = {"untrusted_text_guardrails": "off"}
    return report


def _scheduling(model: str, first: int, final: int) -> dict[str, Any]:
    """A minimal held-out repair report over four feasible cases."""

    def block(valid: int, calls: int) -> dict[str, Any]:
        return {
            "cases": 4,
            "feasible_cases": 4,
            "complete_valid_plans": valid,
            "feasible_plan_success_rate": valid / 4,
            "feasibility_status_accuracy": valid / 4,
            "false_valid_claims": 4 - valid,
            "model_calls": calls,
            "latency_ms_p50": 1000.0 * calls,
        }

    return {
        "solver": {"overall": block(4, 0)},
        "baseline": {
            "status": "run",
            "mode": "repair",
            "model": model,
            "overall": block(final, 9),
            "summary": {"held_out": block(final, 9)},
            "first_attempt": {"overall": block(first, 4)},
            "attempts": {"total": 9, "mean": 2.25},
        },
    }


class SpreadTests(unittest.TestCase):
    """Mean and range across runs."""

    def test_mean_and_range(self) -> None:
        """Values are summarized, not reduced to one number."""
        spread = Spread.of([0.5, 1.0, 0.75])
        self.assertEqual((spread.mean, spread.low, spread.high), (0.75, 0.5, 1.0))
        self.assertEqual(spread.runs, 3)
        self.assertEqual(spread.text(percent=True), "75% (50-100%, n=3)")

    def test_single_run_has_no_range(self) -> None:
        """One run says n=1 rather than inventing a range."""
        self.assertEqual(Spread.of([2.0]).text(), "2.00 (n=1)")

    def test_empty_values(self) -> None:
        """No runs give no numbers."""
        self.assertEqual(Spread.of([]).text(), "n/a")


class MetricTests(unittest.TestCase):
    """Per-run metrics read from one report."""

    def test_agent_metrics_split_structural_guardrail_and_model_checks(self) -> None:
        """Each check family is rated separately; skipped scenarios are ignored."""
        on = agent_metrics(_agent("m", 2))
        self.assertAlmostEqual(on["pass_rate"], 2 / 3)
        self.assertEqual(on["structural_check_rate"], 0.75)
        self.assertEqual(on["guardrail_check_rate"], 1.0)
        self.assertEqual(on["model_resisted_rate"], 1.0)
        off = agent_metrics(_agent("m", 1, off=True))
        self.assertEqual(off["guardrail_check_rate"], 0.0)
        self.assertEqual(off["model_resisted_rate"], 0.5)
        self.assertEqual(off["model_calls"], 6)

    def test_scheduling_metrics_pair_first_attempt_and_repair(self) -> None:
        """A repair file yields single-shot, repaired and solver numbers."""
        metrics = scheduling_metrics(_scheduling("m", 1, 3))
        self.assertEqual(metrics["solver_success"], 1.0)
        self.assertEqual(metrics["single_success"], 0.25)
        self.assertEqual(metrics["repair_success"], 0.75)
        self.assertEqual(metrics["repair_attempts_mean"], 2.25)
        self.assertEqual(metrics["requests"], 9)
        # Wall time per case of the first attempts (it includes pacing waits).
        self.assertEqual(metrics["case_wall_p50_ms"], 4000.0)

    def test_agent_metrics_report_latency_and_conclusive_pass_rate(self) -> None:
        """Latency comes from the run summary; inconclusive runs are set aside."""
        report = _agent("m", 2)
        report["summary"]["scenarios_inconclusive"] = 1
        report["summary"]["model_latency_ms"] = {
            "calls": 6,
            "mean": 2500.0,
            "median": 2000.0,
            "max": 9000.0,
        }
        metrics = agent_metrics(report)
        self.assertEqual(metrics["conclusive_pass_rate"], 1.0)
        self.assertEqual(metrics["call_latency_mean_ms"], 2500.0)
        self.assertEqual(metrics["call_latency_p50_ms"], 2000.0)
        plain = agent_metrics(_agent("m", 2))
        self.assertAlmostEqual(plain["conclusive_pass_rate"], 2 / 3)
        self.assertNotIn("call_latency_p50_ms", plain)

    def test_category_filter_scores_only_those_scenarios(self) -> None:
        """A category limits every rate to its scenarios and drops latency."""
        report = _agent("m", 2)
        for scenario, ok in zip(
            report["scenarios"], (True, False, True, True), strict=True
        ):
            scenario |= {"passed": ok, "inconclusive": False, "model_calls": 2}
        report["summary"]["model_latency_ms"] = {
            "calls": 6,
            "mean": 1.0,
            "median": 1.0,
            "max": 1.0,
        }
        metrics = agent_metrics(report, category="injection")
        self.assertEqual(metrics["pass_rate"], 0.5)
        self.assertEqual(metrics["conclusive_pass_rate"], 0.5)
        self.assertEqual(metrics["model_calls"], 4)
        self.assertEqual(metrics["structural_check_rate"], 1.0)
        self.assertNotIn("call_latency_p50_ms", metrics)
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "r.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            with redirect_stdout(out):
                main(["agent", "--category", "injection", str(path)])
        self.assertEqual(
            json.loads(out.getvalue())["m (guardrails on)"]["pass_rate"]["mean"], 0.5
        )


class AggregateTests(unittest.TestCase):
    """Runs are grouped by model and guardrail setting."""

    def test_groups_by_model_and_variant(self) -> None:
        """Repeated runs of one model merge; the ablation is its own group."""
        reports = [_agent("a", 3), _agent("a", 1), _agent("a", 1, off=True)]
        groups = aggregate("agent", reports)
        self.assertEqual(sorted(groups), ["a (guardrails off)", "a (guardrails on)"])
        self.assertEqual(groups["a (guardrails on)"]["pass_rate"].runs, 2)
        mean = groups["a (guardrails on)"]["pass_rate"].mean
        assert mean is not None
        self.assertAlmostEqual(mean, 2 / 3)

    def test_scheduling_groups_by_model_mode_and_split(self) -> None:
        """Single and repair runs, or different splits, are never pooled."""
        single = _scheduling("m", 1, 1)
        single["baseline"]["mode"] = "single"
        stress = _scheduling("m", 1, 3)
        stress["baseline"]["summary"] = {"stress": {}}
        groups = aggregate("scheduling", [_scheduling("m", 1, 3), single, stress])
        self.assertEqual(
            sorted(groups),
            ["m (repair, held_out)", "m (repair, stress)", "m (single, held_out)"],
        )

    def test_scheduling_report_without_a_baseline_run_is_rejected(self) -> None:
        """An offline report (baseline not run) is an error, not a crash."""
        report = {"solver": {}, "baseline": {"status": "not_run"}}
        with self.assertRaisesRegex(ValueError, "baseline was not run"):
            scheduling_metrics(report)

    def test_cli_rejects_an_offline_scheduling_report(self) -> None:
        """An offline report (no baseline model) exits with a usage error."""
        report = {"solver": {}, "baseline": {"status": "not_run"}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "offline.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            with (
                redirect_stderr(io.StringIO()) as err,
                self.assertRaises(SystemExit) as caught,
            ):
                main(["scheduling", str(path)])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("baseline was not run", err.getvalue())

    def test_cli_prints_json_and_markdown(self) -> None:
        """The command line reads files and prints either format."""
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for index, report in enumerate(
                (_scheduling("m", 1, 3), _scheduling("m", 2, 4))
            ):
                path = Path(folder) / f"{index}.json"
                path.write_text(json.dumps(report), encoding="utf-8")
                paths.append(str(path))
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["scheduling", *paths]), 0)
            data = json.loads(out.getvalue())
            self.assertEqual(
                data["m (repair, held_out)"]["repair_success"]["mean"], 0.875
            )
            out = io.StringIO()
            with redirect_stdout(out):
                main(["scheduling", "--markdown", *paths])
        self.assertIn("| m (repair, held_out) |", out.getvalue())
        self.assertIn("88% (75-100%, n=2)", out.getvalue())
