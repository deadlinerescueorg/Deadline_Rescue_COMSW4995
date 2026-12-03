"""Run the fixed scheduling benchmark and an optional single-shot baseline.

The solver runs with a deterministic CP-SAT budget (one worker) so results
near the limit reproduce across machines; the wall-clock cap is only a guard.
"""

import argparse
import json
import os
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from functools import partial
from importlib.metadata import version
from math import ceil
from pathlib import Path
from platform import python_version
from statistics import median
from time import perf_counter
from typing import Literal

import httpx2
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from agent.llm import RequestLimits, post_within_deadline
from agent.providers import (
    OPENROUTER,
    Provider,
    UnknownProviderError,
    add_provider_arguments,
    api_key_for,
    selected_provider,
)
from scheduling.models import ScheduleRequest, Session, as_utc
from scheduling.replan import plan_changes, replan_schedule
from scheduling.validation import validate_schedule

from .cases import Scenario, evaluation_cases, stress_cases

BASELINE_MAX_TOKENS = 4096
# Per-phase httpx timeout (connect, read, write): how long a silent connection
# may stall. It does not bound the request, because a provider that keeps
# sending bytes while the model thinks resets the read timer.
BASELINE_PHASE_TIMEOUT_SECONDS = 30
# True total deadline for one request, enforced by streaming the reply. Slow
# reasoning models need minutes, so this is generous; it is recorded in the
# report as ``total_timeout_seconds``.
BASELINE_TOTAL_TIMEOUT_SECONDS = 180
# Deterministic CP-SAT work units per case, and a generous wall-clock guard.
EVALUATION_DETERMINISTIC_LIMIT = 10.0
EVALUATION_WALL_LIMIT_SECONDS = 120.0
BASELINE_PROMPT = """Create a complete schedule for the revised confirmed inputs.
Return one JSON object with status (feasible, infeasible, or unresolved) and
sessions. Each session has task_id, start, and end as timezone-aware ISO
timestamps. The supplied completed_sessions are recorded history: never schedule
over them. Put remaining work only in sessions. For infeasible or unresolved
outcomes, return an empty sessions array. Use 30-minute blocks, rounding each
remaining estimate up, and respect the planning window, current time, deadlines,
busy times, study windows, prerequisites, and local daily limits, including
completed time and logged_work minutes. Keep as many previous future blocks as
possible after satisfying those requirements."""
_REQUEST_JSON = TypeAdapter(ScheduleRequest)
_SESSION_JSON = TypeAdapter(tuple[Session, ...])


@dataclass(frozen=True)
class Attempt:
    """A solver or model outcome before applying the benchmark's scoring."""

    status: str
    sessions: tuple[Session, ...] = ()
    model_calls: int = 0
    tool_calls: int = 0
    failure: str | None = None
    usage: dict[str, int | float] | None = None


@dataclass(frozen=True)
class CaseResult:
    """Recorded case-level evidence for one planner."""

    case_id: str
    split: str
    evidence: str
    expected_feasible: bool
    status: str
    correct_status: bool
    complete_valid: bool
    false_valid_claim: bool
    recorded_completed_work: bool
    completed_work_preserved: bool
    moved_sessions: int | None
    latency_ms: float
    model_calls: int
    tool_calls: int
    violations: tuple[str, ...]
    failure: str | None
    usage: dict[str, int | float] | None


def _keeps_history(history: Sequence[Session], sessions: Sequence[Session]) -> bool:
    """Report whether no proposed block overlaps a recorded completed block.

    History comes from the request, not from the planner's output, so a
    planner is never penalized for not echoing it. Unreadable timestamps
    count as overwriting history.
    """
    try:
        done = [(as_utc(block.start), as_utc(block.end)) for block in history]
        planned = [(as_utc(block.start), as_utc(block.end)) for block in sessions]
    except (OverflowError, ValueError):
        return False
    return not any(
        start < end_done and start_done < end
        for start, end in planned
        for start_done, end_done in done
    )


def assess(case: Scenario, attempt: Attempt, latency_ms: float) -> CaseResult:
    """Score the claim, proposed schedule, and history against independent evidence."""
    expected = case.witness is not None
    claimed = attempt.status in ("feasible", "optimal")
    issues = validate_schedule(case.request, attempt.sessions) if claimed else ()
    history = case.request.completed_sessions
    preserved = _keeps_history(history, attempt.sessions)
    valid = claimed and not issues and preserved
    correct = (
        valid if expected else attempt.status == "infeasible" and not attempt.sessions
    )
    moved = (
        len(plan_changes(case.previous, attempt.sessions, case.request.now).moved)
        if valid
        else None
    )
    return CaseResult(
        case_id=case.case_id,
        split=case.split,
        evidence=case.evidence,
        expected_feasible=expected,
        status=attempt.status,
        correct_status=correct,
        complete_valid=valid,
        false_valid_claim=claimed and not valid,
        recorded_completed_work=bool(history),
        completed_work_preserved=preserved,
        moved_sessions=moved,
        latency_ms=round(latency_ms, 3),
        model_calls=attempt.model_calls,
        tool_calls=attempt.tool_calls,
        violations=tuple(issue.code.value for issue in issues),
        failure=attempt.failure,
        usage=attempt.usage,
    )


def solver_attempt(case: Scenario) -> Attempt:
    """Replan from the same confirmed baseline passed to the comparison model."""
    outcome = replan_schedule(
        case.request,
        previous_sessions=case.previous,
        time_limit_seconds=EVALUATION_WALL_LIMIT_SECONDS,
        deterministic_time_limit=EVALUATION_DETERMINISTIC_LIMIT,
    )
    return Attempt(
        outcome.schedule.status.value, outcome.schedule.sessions, tool_calls=1
    )


def run_cases(
    cases: Sequence[Scenario], planner: Callable[[Scenario], Attempt] = solver_attempt
) -> tuple[CaseResult, ...]:
    """Measure one planning attempt per case, then score it."""
    rows = []
    for case in cases:
        start = perf_counter()
        attempt = planner(case)
        rows.append(assess(case, attempt, (perf_counter() - start) * 1000))
    return tuple(rows)


def summary(rows: Sequence[CaseResult]) -> dict[str, int | float | None]:
    """Report validity and status rates alongside latency and change counts."""
    feasible = [row for row in rows if row.expected_feasible]
    complete = sum(row.complete_valid for row in feasible)
    correct = sum(row.correct_status for row in rows)
    history = [row for row in rows if row.recorded_completed_work]
    times = sorted(row.latency_ms for row in rows)
    moves = [row.moved_sessions for row in rows if row.moved_sessions is not None]
    return {
        "cases": len(rows),
        "feasible_cases": len(feasible),
        "complete_valid_plans": complete,
        "feasible_plan_success_rate": complete / len(feasible) if feasible else None,
        "correct_status": correct,
        "feasibility_status_accuracy": correct / len(rows) if rows else None,
        "false_valid_claims": sum(row.false_valid_claim for row in rows),
        "completed_work_cases": len(history),
        "completed_work_preserved": sum(
            row.completed_work_preserved for row in history
        ),
        "latency_ms_p50": median(times) if times else None,
        "latency_ms_p95": times[ceil(0.95 * len(times)) - 1] if times else None,
        "moved_sessions": sum(moves),
        "plans_with_change_metrics": len(moves),
        "model_calls": sum(row.model_calls for row in rows),
        "tool_calls": sum(row.tool_calls for row in rows),
    }


class _ModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["feasible", "infeasible", "unresolved"]
    sessions: tuple[Session, ...]
    # Tolerated for older prompts; scoring reads history from the request.
    completed_sessions: tuple[Session, ...] = ()


class _Message(BaseModel):
    content: str


class _Choice(BaseModel):
    message: _Message


class _Usage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost: float | None = None


class _Completion(BaseModel):
    choices: list[_Choice] = Field(min_length=1)
    usage: _Usage | None = None


def openrouter_attempt(
    case: Scenario,
    *,
    model: str,
    api_key: str,
    provider: Provider = OPENROUTER,
    transport: httpx2.BaseTransport | None = None,
) -> Attempt:
    """Ask one model to plan from confirmed inputs, with no tools or retries.

    ``provider`` is any allowlisted OpenAI-compatible provider (the name stays
    from when OpenRouter was the only one).
    """
    inputs = {
        "request": _REQUEST_JSON.dump_python(
            case.request, mode="json", exclude={"_day_boundaries", "_completed_work"}
        ),
        "previous_sessions": _SESSION_JSON.dump_python(case.previous, mode="json"),
    }
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": BASELINE_MAX_TOKENS,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": BASELINE_PROMPT},
            {"role": "user", "content": json.dumps(inputs)},
        ],
    }
    try:
        response = post_within_deadline(
            provider.url,
            headers=provider.request_headers(api_key),
            json=provider.request_body(payload),
            limits=RequestLimits(
                BASELINE_PHASE_TIMEOUT_SECONDS, BASELINE_TOTAL_TIMEOUT_SECONDS
            ),
            transport=transport,
        )
        response.raise_for_status()
        completion = _Completion.model_validate_json(response.content)
        result = _ModelOutput.model_validate_json(completion.choices[0].message.content)
    except httpx2.TimeoutException:
        return Attempt("unresolved", model_calls=1, failure="provider_timeout")
    except httpx2.HTTPStatusError as error:
        return Attempt(
            "error", model_calls=1, failure=f"http_{error.response.status_code}"
        )
    except httpx2.RequestError:
        return Attempt("error", model_calls=1, failure="provider_unavailable")
    except ValidationError:
        return Attempt("invalid", model_calls=1, failure="invalid_response")
    return Attempt(
        result.status,
        result.sessions,
        model_calls=1,
        usage=completion.usage.model_dump(exclude_none=True)
        if completion.usage
        else None,
    )


def _report(rows: Sequence[CaseResult]) -> dict[str, object]:
    return {
        "summary": {
            split: summary(tuple(row for row in rows if row.split == split))
            for split in sorted({row.split for row in rows})
        },
        "overall": summary(rows),
        "cases": [asdict(row) for row in rows],
    }


def _baseline_report(
    cases: Sequence[Scenario],
    model: str | None,
    provider: Provider = OPENROUTER,
    key_env: str | None = None,
) -> dict[str, object]:
    key = api_key_for(provider, os.environ, key_env)
    if not key:
        # Name the variable, never its value.
        return {
            "status": "not_run",
            "reason": f"{key_env or provider.key_env} is unavailable.",
        }
    if model is None:
        return {
            "status": "not_run",
            "reason": f"No {provider.label} model was requested.",
        }
    rows = run_cases(
        cases, partial(openrouter_attempt, model=model, api_key=key, provider=provider)
    )
    return {
        "status": "run",
        "provider": provider.name,
        "model": model,
        "temperature": 0,
        "max_tokens": BASELINE_MAX_TOKENS,
        "phase_timeout_seconds": BASELINE_PHASE_TIMEOUT_SECONDS,
        "total_timeout_seconds": BASELINE_TOTAL_TIMEOUT_SECONDS,
        "system_prompt": BASELINE_PROMPT,
        **_report(rows),
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run every partition by default and emit a JSON report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--split",
        choices=("all", "development", "held_out", "stress"),
        default="all",
    )
    parser.add_argument(
        "--baseline-model", help="Model ID (for --provider) for the optional baseline"
    )
    add_provider_arguments(parser)
    parser.add_argument(
        "--output", type=Path, help="Write the JSON report to this file"
    )
    args = parser.parse_args(argv)
    try:
        provider = selected_provider(os.environ, args.provider)
    except UnknownProviderError as error:
        parser.error(str(error))
    cases = tuple(
        case
        for case in (*evaluation_cases(), *stress_cases())
        if args.split in ("all", case.split)
    )
    report = {
        "runtime": {
            "python_version": python_version(),
            "ortools_version": version("ortools"),
        },
        "solver": {
            "name": "OR-Tools min-cost flow and CP-SAT",
            "deterministic_time_limit": EVALUATION_DETERMINISTIC_LIMIT,
            "wall_time_limit_seconds": EVALUATION_WALL_LIMIT_SECONDS,
            **_report(run_cases(cases)),
        },
        "baseline": _baseline_report(
            cases, args.baseline_model, provider, args.api_key_env
        ),
    }
    data = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(data, encoding="utf-8")
    else:
        print(data, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
