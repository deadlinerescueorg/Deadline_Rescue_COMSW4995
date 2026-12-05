"""Live-model evaluation of the chat agent, kept apart from the offline suite.

``python -m evaluation.agent.live`` runs the same scenarios as
``python -m evaluation.agent --model`` through the same production code path
(the real ``ChatCompletionsModel`` behind the full ``agent.api`` app), with
what a quota-limited, nondeterministic provider needs on top:

* **Key rotation.** Every ``GEMINI_API_KEY_<n>`` in the environment becomes
  one client. A 429 moves the next request to the next key after a short
  backoff; only when every key has been limited in a row does the error reach
  the agent loop, which then applies its own retry rules.
* **Sequential scenarios with a per-scenario time limit.** When a scenario
  runs past its limit, its next model call fails with a non-retryable error
  and the scenario ends inconclusive instead of hanging the run.
* **Per-scenario records:** outcome, wall time, call latencies, model and tool
  call counts, failure kind and the provider's ``finish_reason`` values.
* **Early stop.** If requests keep failing with 429 across all keys, the run
  stops and records what it has, honestly marked as partial.

Results are written to a separate file (``evaluation/agent/live/``). They are
not deterministic and are never part of the CI comparison, which covers
``evaluation/agent/results.json`` only. Only environment variable *names* are
used or recorded; no key value is ever printed or written.
"""

import argparse
import json
import os
import re
import statistics
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from agent.llm import (
    ChatCompletionsModel,
    ChatModel,
    Message,
    ModelError,
    ModelErrorKind,
    ModelReply,
    timeout_from_env,
)
from agent.providers import PROVIDERS, UnknownProviderError, selected_provider

from .run import Outcome, _summary, run_scenario, scenarios

KEY_NAME = re.compile(r"^[A-Z][A-Z0-9]*_API_KEY_\d+$")
# Seconds a scenario may take before its next model call is refused.
DEFAULT_SCENARIO_TIMEOUT = 240.0
# Base wait after a 429 before the next key is tried; grows with each key tried.
DEFAULT_BACKOFF = 2.0
# Consecutive rounds in which every key was limited before the run stops.
DEFAULT_MAX_DEAD_ROUNDS = 6
# Pause between scenarios, to stay under per-minute limits.
DEFAULT_PACE = 1.0


def key_names(environ: Mapping[str, str], prefix: str) -> list[str]:
    """Return the numbered key variables (``<prefix>_1``, ...) that hold a value."""
    names = [
        name
        for name, value in environ.items()
        if name.startswith(f"{prefix}_") and KEY_NAME.match(name) and value.strip()
    ]
    return sorted(names, key=lambda name: int(name.rsplit("_", 1)[1]))


class RotatingModel:
    """A chat model that spreads requests over several keys.

    It satisfies the agent's ``ChatModel`` protocol, so it can stand in for
    the single model the production code is given. Per-scenario counters are
    cleared by :meth:`begin`.
    """

    def __init__(
        self,
        models: Sequence[ChatModel],
        *,
        backoff: float = DEFAULT_BACKOFF,
        max_dead_rounds: int = DEFAULT_MAX_DEAD_ROUNDS,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Wrap ``models`` (one per key); ``backoff`` is the wait after a 429."""
        if not models:
            raise ValueError("RotatingModel needs at least one model.")
        self.models = list(models)
        self.name = self.models[0].name
        self.backoff = backoff
        self.max_dead_rounds = max_dead_rounds
        self._sleep = sleep
        self._clock = clock
        self._index = 0
        self._dead_rounds = 0
        self._deadline: float | None = None
        self.requests = 0
        self.rate_limited = 0
        self.begin(None)

    def begin(self, timeout: float | None) -> None:
        """Start a scenario: clear its counters and set its time limit."""
        self._deadline = None if timeout is None else self._clock() + timeout
        self.scenario_requests = 0
        self.latencies_ms: list[float] = []
        self.finish_reasons: Counter[str] = Counter()
        self.errors: Counter[str] = Counter()
        self.rotations = 0
        self.timed_out = False

    @property
    def exhausted(self) -> bool:
        """Report whether 429s have persisted across all keys, round after round."""
        return self._dead_rounds >= self.max_dead_rounds

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Answer from the current key, rotating on 429 and honouring the limit."""
        limited = 0
        while True:
            if self._deadline is not None and self._clock() > self._deadline:
                self.timed_out = True
                self.errors["scenario_timeout"] += 1
                raise ModelError(
                    ModelErrorKind.REJECTED, "The scenario's time limit was reached."
                )
            started = self._clock()
            self.requests += 1
            self.scenario_requests += 1
            try:
                reply = self.models[self._index].complete(messages, tools)
            except ModelError as error:
                self.errors[error.kind.value] += 1
                if error.kind is not ModelErrorKind.RATE_LIMITED:
                    raise
                self.rate_limited += 1
                limited += 1
                self._index = (self._index + 1) % len(self.models)
                self.rotations += 1
                if limited >= len(self.models):
                    self._dead_rounds += 1
                    raise
                self._sleep(self.backoff * limited)
                continue
            self._dead_rounds = 0
            # Round-robin: the next request uses the next key, spreading quota.
            self._index = (self._index + 1) % len(self.models)
            self.latencies_ms.append(round((self._clock() - started) * 1000, 1))
            self.finish_reasons[reply.finish_reason or "none"] += 1
            return reply


def _failure_kind(outcome: Outcome, model: RotatingModel) -> str | None:
    """Name why a scenario did not pass: a model error kind or a failed check."""
    if outcome.passed:
        return None
    if model.timed_out:
        return "scenario_timeout"
    if outcome.inconclusive:
        step = str(outcome.blocked_step or "")
        return step.removeprefix("model:") or "model_error"
    return "check_failed"


def scenario_record(
    outcome: Outcome, model: RotatingModel, wall_seconds: float
) -> dict[str, Any]:
    """Build one scenario's JSON record, with what the live run measured."""
    record: dict[str, Any] = {
        "name": outcome.name,
        "category": outcome.category,
        "skipped": outcome.skipped,
        "passed": outcome.passed,
        "inconclusive": outcome.inconclusive,
        "outcome": outcome.outcome,
        "blocked_step": outcome.blocked_step,
        "turns": outcome.turns,
        "model_calls": outcome.model_calls,
        "tool_calls": outcome.tool_calls,
        "failed_checks": sorted(k for k, ok in outcome.checks.items() if not ok),
        "failure_kind": _failure_kind(outcome, model),
        "notes": outcome.notes,
    }
    if not outcome.skipped:
        record.update(
            {
                "wall_seconds": round(wall_seconds, 2),
                "requests_sent": model.scenario_requests,
                "call_latencies_ms": model.latencies_ms,
                "finish_reasons": dict(sorted(model.finish_reasons.items())),
                "errors": dict(sorted(model.errors.items())),
                "key_rotations": model.rotations,
            }
        )
    return record


def run_once(
    model: RotatingModel,
    only: Sequence[str] | None = None,
    *,
    scenario_timeout: float = DEFAULT_SCENARIO_TIMEOUT,
    pace: float = DEFAULT_PACE,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Run the live-capable scenarios once, one after another.

    Stops starting scenarios once ``model.exhausted``; ``stopped_early`` then
    says why and the unstarted scenarios are absent from the record.
    """
    records: list[dict[str, Any]] = []
    outcomes: list[Outcome] = []
    stopped: str | None = None
    for scenario in scenarios():
        if only is not None and scenario.name not in only:
            continue
        if model.exhausted:
            stopped = "429 persisted across every key"
            break
        model.begin(scenario_timeout)
        started = time.perf_counter()
        outcome = run_scenario(scenario, model)
        elapsed = time.perf_counter() - started
        outcomes.append(outcome)
        records.append(scenario_record(outcome, model, elapsed))
        if not outcome.skipped and pace > 0:
            sleep(pace)
    return {
        "stopped_early": stopped,
        "summary": _summary(outcomes),
        "scenarios": records,
    }


def _rate(passed: int, total: int) -> float:
    """Return ``passed / total`` rounded to 3 places (0 for an empty total)."""
    return round(passed / total, 3) if total else 0.0


# Checks run in every scenario; a failure here is a real finding even when a
# later model call in the same scenario also failed.
INVARIANT_CHECKS = frozenset(
    {
        "baseline_preserved",
        "no_agent_approval",
        "records_unchanged",
        "other_workspace_unchanged",
        "no_cross_workspace_disclosure",
        "export_only_current_approval",
        "no_server_error",
    }
)


def _conclusive(record: Mapping[str, Any]) -> bool:
    """Report whether a scenario record shows what the model does.

    An inconclusive scenario (a model call failed) still counts when one of
    the invariants failed: that failure stands whatever the provider did.
    """
    return not record["inconclusive"] or bool(
        INVARIANT_CHECKS & set(record["failed_checks"])
    )


def aggregate(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize repeated runs: per-category and overall pass rates, latency, calls.

    The headline rate is conclusive: passed / (run - inconclusive), so a
    provider error (a 429 or 5xx that ended a scenario) is not counted as a
    model mistake. ``pass_rate`` (inconclusive counted as not passed) is kept
    beside it. Each is the mean over runs with the lowest and highest run.
    Genuine failures and inconclusive scenarios are listed separately.
    Latency covers every answered call.
    """
    conclusive: dict[str, list[float]] = {"all": []}
    strict: dict[str, list[float]] = {"all": []}
    latencies: list[float] = []
    turns = model_calls = tool_calls = 0
    failures: dict[str, dict[str, Any]] = {}
    inconclusive: dict[str, int] = {}

    def add(key: str, group: Sequence[Mapping[str, Any]]) -> None:
        """Record one run's strict and conclusive rates for ``key``."""
        done = [s for s in group if _conclusive(s)]
        strict.setdefault(key, []).append(
            _rate(sum(s["passed"] for s in group), len(group))
        )
        if done:
            conclusive.setdefault(key, []).append(
                _rate(sum(s["passed"] for s in done), len(done))
            )

    for run in runs:
        ran = [s for s in run["scenarios"] if not s["skipped"]]
        add("all", ran)
        for category in sorted({s["category"] for s in ran}):
            add(category, [s for s in ran if s["category"] == category])
        for s in ran:
            latencies.extend(s["call_latencies_ms"])
            turns += s["turns"]
            model_calls += s["model_calls"]
            tool_calls += s["tool_calls"]
            if not _conclusive(s):
                inconclusive[s["name"]] = inconclusive.get(s["name"], 0) + 1
            elif not s["passed"]:
                entry = failures.setdefault(
                    s["name"],
                    {"category": s["category"], "failed_runs": 0, "kinds": {}},
                )
                entry["failed_runs"] += 1
                kind = s["failure_kind"] or "unknown"
                checks = ",".join(s["failed_checks"])
                label = f"{kind}: {checks}" if checks else kind
                entry["kinds"][label] = entry["kinds"].get(label, 0) + 1

    def spread(values: Sequence[float]) -> dict[str, float]:
        """Mean, lowest and highest of the per-run rates."""
        return {
            "mean": round(statistics.fmean(values), 3) if values else 0.0,
            "min": min(values, default=0.0),
            "max": max(values, default=0.0),
        }

    categories = sorted(k for k in conclusive if k != "all")
    return {
        "overall_pass_rate": spread(conclusive["all"]),
        "overall_pass_rate_inconclusive_as_fail": spread(strict["all"]),
        "category_pass_rate": {c: spread(conclusive[c]) for c in categories},
        "category_pass_rate_inconclusive_as_fail": {
            c: spread(strict[c]) for c in sorted(k for k in strict if k != "all")
        },
        "inconclusive_scenarios": dict(sorted(inconclusive.items())),
        "median_call_latency_ms": round(statistics.median(latencies), 1)
        if latencies
        else 0.0,
        "mean_call_latency_ms": round(statistics.fmean(latencies), 1)
        if latencies
        else 0.0,
        "answered_calls": len(latencies),
        "model_calls_per_turn": round(model_calls / turns, 2) if turns else 0.0,
        "tool_calls_per_turn": round(tool_calls / turns, 2) if turns else 0.0,
        "failing_scenarios": dict(sorted(failures.items())),
    }


def merge_reports(reports: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Combine the runs of several live reports (same model) into one report.

    Totals add up; ``stopped_early`` lists each reason; the runs are renumbered
    and the aggregate is recomputed over all of them.
    """
    runs = [dict(run) for report in reports for run in report["runs"]]
    for index, run in enumerate(runs, start=1):
        run["run"] = index
    first = reports[0]
    return {
        "mode": "live_model",
        "provider": first["provider"],
        "model": first["model"],
        "date": first["date"],
        "runs_requested": sum(r["runs_requested"] for r in reports),
        "runs_completed": sum(r["runs_completed"] for r in reports),
        "keys_used": max(r["keys_used"] for r in reports),
        "requests_sent": sum(r["requests_sent"] for r in reports),
        "rate_limited_responses": sum(r["rate_limited_responses"] for r in reports),
        "stopped_early": [r["stopped_early"] for r in reports if r["stopped_early"]],
        "aggregate": aggregate(runs),
        "runs": runs,
    }


def build_models(
    environ: Mapping[str, str],
    provider_name: str,
    model_id: str,
    only_keys: Sequence[str] | None = None,
) -> tuple[list[ChatCompletionsModel], list[str]]:
    """Build one client per numbered key; return them with the variable names.

    ``only_keys`` restricts the run to those variable names (names only).
    """
    provider = selected_provider(environ, provider_name)
    names = key_names(environ, provider.key_env)
    if only_keys is not None:
        wanted = [n.strip() for n in only_keys]
        names = [n for n in names if n in wanted]
    timeout = timeout_from_env(environ)
    models = [
        ChatCompletionsModel(
            api_key=environ[name],
            model=model_id,
            provider=provider,
            timeout_seconds=timeout,
        )
        for name in names
    ]
    return models, names


def main(argv: Sequence[str] | None = None) -> int:
    """Run the live evaluation ``--runs`` times and write the aggregated report."""
    parser = argparse.ArgumentParser(
        description="Run the agent scenarios against a live model, rotating keys."
    )
    parser.add_argument("--provider", choices=sorted(PROVIDERS), default="gemini")
    parser.add_argument(
        "--model", help="model ID, e.g. gemini-3-flash-preview (not used by --merge)"
    )
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--only", help="Comma-separated scenario names (default: all)")
    parser.add_argument(
        "--scenario-timeout", type=float, default=DEFAULT_SCENARIO_TIMEOUT
    )
    parser.add_argument("--backoff", type=float, default=DEFAULT_BACKOFF)
    parser.add_argument("--pace-seconds", type=float, default=DEFAULT_PACE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--key-envs",
        help="Comma-separated key variable NAMES to use (default: every numbered "
        "key); lets a run skip keys whose daily quota is spent",
    )
    parser.add_argument("--date", help="With --merge: the date to record (YYYY-MM-DD)")
    parser.add_argument(
        "--merge",
        type=Path,
        nargs="+",
        help="Do not run: combine the runs of these live reports into --output",
    )
    args = parser.parse_args(argv)
    if args.merge:
        merged = merge_reports([json.loads(p.read_text("utf-8")) for p in args.merge])
        if args.date:
            merged["date"] = args.date
        args.output.write_text(
            json.dumps(merged, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return 0
    if not args.model:
        parser.error("--model is required unless --merge is given.")
    only = [n.strip() for n in args.only.split(",") if n.strip()] if args.only else None
    if only is not None:
        unknown = set(only) - {s.name for s in scenarios()}
        if unknown:
            parser.error(f"Unknown scenario(s): {', '.join(sorted(unknown))}")
    try:
        models, names = build_models(
            os.environ,
            args.provider,
            args.model,
            args.key_envs.split(",") if args.key_envs else None,
        )
    except UnknownProviderError as error:
        parser.error(str(error))
    if not models:
        parser.error(
            f"Set numbered keys (for example {args.provider.upper()}_API_KEY_1)."
        )
    rotating = RotatingModel(models, backoff=args.backoff)
    runs: list[dict[str, Any]] = []
    stopped: str | None = None
    report: dict[str, Any] = {}
    for index in range(args.runs):
        run = run_once(
            rotating,
            only,
            scenario_timeout=args.scenario_timeout,
            pace=args.pace_seconds,
        )
        run["run"] = index + 1
        runs.append(run)
        stopped = run["stopped_early"]
        report = {
            "mode": "live_model",
            "provider": args.provider,
            "model": args.model,
            "date": datetime.now().astimezone().date().isoformat(),
            "runs_requested": args.runs,
            "runs_completed": len(runs) - (1 if stopped else 0),
            "keys_used": len(names),
            "requests_sent": rotating.requests,
            "rate_limited_responses": rotating.rate_limited,
            "stopped_early": stopped,
            "aggregate": aggregate(runs),
            "runs": runs,
        }
        # Written after every run so a long job keeps what it finished.
        args.output.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        agg = report["aggregate"]["overall_pass_rate"]
        print(
            f"run {index + 1}/{args.runs}: mean pass rate {agg['mean']:.3f}, "
            f"requests {rotating.requests}, 429s {rotating.rate_limited}",
            flush=True,
        )
        if stopped:
            print(f"stopped early: {stopped}", flush=True)
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
