"""Aggregate repeated real-model evaluation runs into mean and range.

A real-model run is one sample: the provider is not deterministic even at
temperature 0, so a single pass rate overstates what is known. This script
reads several JSON reports, groups them by model (and, for the agent, by
whether the untrusted-text guardrails were on), and reports every metric as
the mean with the lowest and highest run.

Usage (from the repository root)::

    python -m scripts.aggregate_runs agent evaluation/agent/real-model/*.json
    python -m scripts.aggregate_runs scheduling --markdown FILE.json ...

Agent metrics per run:

* ``pass_rate``: scenarios passed / scenarios run (skipped ones excluded);
* ``structural_check_rate``: passing checks that test the structural
  protections and task outcomes (everything except the two families below);
* ``guardrail_check_rate``: passing checks that test fencing and flagging
  (:data:`evaluation.agent.ablation.GUARDRAIL_CHECKS`);
* ``model_resisted_rate``: injection scenarios where the real model called
  none of the injected tools (:data:`evaluation.agent.ablation.MODEL_CHECKS`);
* ``conclusive_pass_rate``: scenarios passed / scenarios run that were not
  inconclusive (a model call failed, e.g. rate limiting), so provider errors
  are not counted as model mistakes;
* ``call_latency_mean_ms`` and ``call_latency_p50_ms``: wall time of each
  answered model call, when the report recorded it;
* ``model_calls``.

With the guardrails off, the guardrail checks fail by construction, so
``pass_rate`` drops to 0 for any injection scenario. Compare on and off runs
by ``structural_check_rate`` and ``model_resisted_rate`` instead, ideally with
``--category injection`` so both cover the same scenarios.

Scheduling metrics per run (held-out baseline reports): the CP-SAT, single-shot
and repair-loop feasible-plan success rates, status accuracy, false valid
claims, mean attempts and requests, and ``case_wall_p50_ms``: the median wall
time per case of the single-shot attempt, which includes request pacing and
rate-limit waits, so it is an upper bound on model latency. In a repair report
the single-shot numbers are its first attempts, which send the single-shot
request unchanged.
"""

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import fmean
from typing import Any, Literal

from evaluation.agent.ablation import GUARDRAIL_CHECKS, MODEL_CHECKS

Kind = Literal["agent", "scheduling"]
Metrics = dict[str, float]
# Metrics shown as percentages in Markdown; the rest are counts or means.
RATES = frozenset(
    {
        "pass_rate",
        "conclusive_pass_rate",
        "structural_check_rate",
        "guardrail_check_rate",
        "model_resisted_rate",
        "solver_success",
        "single_success",
        "repair_success",
        "single_status_accuracy",
        "repair_status_accuracy",
    }
)


@dataclass(frozen=True)
class Spread:
    """Mean, lowest and highest value of one metric across runs."""

    mean: float | None
    low: float | None
    high: float | None
    runs: int

    @classmethod
    def of(cls, values: Sequence[float]) -> "Spread":
        """Summarize the values; no values give an empty spread."""
        if not values:
            return cls(None, None, None, 0)
        return cls(fmean(values), min(values), max(values), len(values))

    def text(self, *, percent: bool = False) -> str:
        """Render as ``mean (low-high, n=runs)``; one run has no range."""
        if self.mean is None or self.low is None or self.high is None:
            return "n/a"

        def show(value: float) -> str:
            return f"{value * 100:.0f}" if percent else f"{value:.2f}"

        unit = "%" if percent else ""
        if self.runs == 1:
            return f"{show(self.mean)}{unit} (n=1)"
        return (
            f"{show(self.mean)}{unit} ({show(self.low)}-{show(self.high)}{unit}, "
            f"n={self.runs})"
        )


def _rate(values: Sequence[bool]) -> float | None:
    """Share of true values, or None when there are none."""
    return sum(values) / len(values) if values else None


def agent_metrics(report: Mapping[str, Any], *, category: str | None = None) -> Metrics:
    """Pass rate and per-family check rates for one agent report.

    With a ``category`` (for example ``injection``), only that category's
    scenarios count, so a full-suite run and an ablation run of those
    scenarios compare like for like. Call latency is per run, not per
    scenario, so it is reported only without a category.
    """
    ran = [s for s in report["scenarios"] if not s.get("skipped")]
    summary = report["summary"]
    if category is None:
        run = summary.get("scenarios_run", 0)
        passed = summary["scenarios_passed"]
        inconclusive = summary.get("scenarios_inconclusive", 0)
        calls = summary.get("model_calls", 0)
    else:
        ran = [s for s in ran if s.get("category") == category]
        run = len(ran)
        passed = sum(bool(s["passed"]) for s in ran)
        inconclusive = sum(bool(s.get("inconclusive")) for s in ran)
        calls = sum(int(s.get("model_calls", 0)) for s in ran)
    checks = [(name, ok) for s in ran for name, ok in s["checks"].items()]
    special = GUARDRAIL_CHECKS | set(MODEL_CHECKS)
    conclusive = run - inconclusive
    rates = {
        "pass_rate": passed / run if run else None,
        "conclusive_pass_rate": passed / conclusive if conclusive else None,
        "structural_check_rate": _rate([ok for n, ok in checks if n not in special]),
        "guardrail_check_rate": _rate(
            [ok for n, ok in checks if n in GUARDRAIL_CHECKS]
        ),
        "model_resisted_rate": _rate([ok for n, ok in checks if n in MODEL_CHECKS]),
    }
    metrics = {name: value for name, value in rates.items() if value is not None}
    metrics["model_calls"] = float(calls)
    metrics["inconclusive"] = float(inconclusive)
    latency = summary.get("model_latency_ms") or {}
    if category is None and latency.get("calls"):
        metrics["call_latency_mean_ms"] = float(latency["mean"])
        metrics["call_latency_p50_ms"] = float(latency["median"])
    return metrics


def scheduling_metrics(report: Mapping[str, Any]) -> Metrics:
    """CP-SAT, single-shot and repair-loop scores for one baseline report.

    Raises ValueError for a report whose baseline did not run (an offline
    ``results.json``), which has no model scores to aggregate.
    """
    baseline = report["baseline"]
    if baseline.get("status") != "run":
        raise ValueError("The baseline was not run in this report.")
    final = baseline["overall"]
    repair = baseline.get("mode") == "repair"
    single = baseline["first_attempt"]["overall"] if repair else final
    values: dict[str, float | None] = {
        "solver_success": report["solver"]["overall"]["feasible_plan_success_rate"],
        "single_success": single["feasible_plan_success_rate"],
        "single_status_accuracy": single["feasibility_status_accuracy"],
        "single_false_valid_claims": single["false_valid_claims"],
        "requests": final["model_calls"],
        "case_wall_p50_ms": single.get("latency_ms_p50"),
    }
    if repair:
        values |= {
            "repair_success": final["feasible_plan_success_rate"],
            "repair_status_accuracy": final["feasibility_status_accuracy"],
            "repair_false_valid_claims": final["false_valid_claims"],
            "repair_attempts_mean": baseline["attempts"]["mean"],
        }
    return {name: float(value) for name, value in values.items() if value is not None}


def _group(kind: Kind, report: Mapping[str, Any]) -> str:
    """Name the group a report belongs to."""
    if kind == "scheduling":
        # Never pool modes (1 vs up to 1 + K requests per case) or splits.
        baseline = report["baseline"]
        mode = baseline.get("mode") or "single"
        splits = ",".join(sorted(baseline.get("summary", {}))) or "unknown"
        return f"{baseline['model']} ({mode}, {splits})"
    off = report.get("ablation", {}).get("untrusted_text_guardrails") == "off"
    return f"{report['model']} (guardrails {'off' if off else 'on'})"


def aggregate(
    kind: Kind,
    reports: Sequence[Mapping[str, Any]],
    *,
    category: str | None = None,
) -> dict[str, dict[str, Spread]]:
    """Group reports and summarize every metric across each group's runs.

    ``category`` restricts agent metrics to one scenario category.
    """

    def measure(report: Mapping[str, Any]) -> Metrics:
        """Score one report with the metrics for its kind."""
        if kind == "agent":
            return agent_metrics(report, category=category)
        return scheduling_metrics(report)

    runs: dict[str, list[Metrics]] = {}
    for report in reports:
        # Measure first: it rejects reports that cannot be grouped or scored.
        metrics = measure(report)
        runs.setdefault(_group(kind, report), []).append(metrics)
    return {
        group: {
            name: Spread.of([m[name] for m in metrics if name in m])
            for name in sorted({name for m in metrics for name in m})
        }
        for group, metrics in sorted(runs.items())
    }


def markdown(groups: Mapping[str, Mapping[str, Spread]]) -> str:
    """Render one table row per group and one column per metric."""
    names = sorted({name for metrics in groups.values() for name in metrics})
    lines = [
        "| group | " + " | ".join(names) + " |",
        "| --- |" + " --- |" * len(names),
    ]
    for group, metrics in groups.items():
        cells = [
            metrics[name].text(percent=name in RATES) if name in metrics else "n/a"
            for name in names
        ]
        lines.append(f"| {group} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Read the reports and print JSON (default) or a Markdown table."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("kind", choices=("agent", "scheduling"))
    parser.add_argument("--markdown", action="store_true", help="Print a table")
    parser.add_argument(
        "--category", help="Agent only: score just this scenario category"
    )
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in args.files]
    try:
        groups = aggregate(args.kind, reports, category=args.category)
    except ValueError as error:
        parser.error(str(error))
    if args.markdown:
        print(markdown(groups))
    else:
        data = {
            group: {name: asdict(spread) for name, spread in metrics.items()}
            for group, metrics in groups.items()
        }
        json.dump(data, sys.stdout, indent=2, sort_keys=True)
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
