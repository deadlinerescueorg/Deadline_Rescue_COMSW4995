"""Tests for benchmark scoring and the optional single-shot baseline."""

import io
import json
import time
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx2

from agent.providers import OPENROUTER_URL
from evaluation.scheduling.cases import evaluation_cases, stress_cases
from evaluation.scheduling.run import (
    Attempt,
    assess,
    main,
    openrouter_attempt,
    run_cases,
    solver_attempt,
    summary,
)


class LoadedMachineTests(unittest.TestCase):
    """Evaluation results must not depend on how busy the machine is."""

    def test_a_late_start_leaves_the_stress_replans_unchanged(self) -> None:
        """A search that starts two minutes late still finds the same plan.

        The chained-prerequisite stress replans are the evaluation's longest
        CP-SAT searches. Their deterministic budget, at one worker, fixes the
        result; the wall-clock limit is only a safety net, so a heavily loaded
        machine (here: two minutes lost before the search starts) must not
        reach it and cut the search short.
        """
        case = next(c for c in stress_cases() if c.case_id == "chained_afternoons-01")
        expected = solver_attempt(case)
        real, calls = time.monotonic, [0]

        def late() -> float:
            """Start the clock on time, then report two minutes more."""
            calls[0] += 1
            return real() + (0.0 if calls[0] == 1 else 119.0)

        with patch("scheduling.solver.monotonic", late):
            slowed = solver_attempt(case)
        self.assertEqual(slowed.status, expected.status)
        self.assertEqual(slowed.sessions, expected.sessions)


class EvaluationTests(unittest.TestCase):
    """Compare solver and model attempts through the same validity rules."""

    def setUp(self) -> None:
        """Use one reproducible progress case and one capacity counterexample."""
        cases = evaluation_cases()
        self.feasible = next(case for case in cases if case.family == "progress")
        self.infeasible = next(case for case in cases if case.family == "deadline")

    def test_scores_valid_plans_and_rejects_false_valid_claims(self) -> None:
        """Count a complete schedule only after validation and history checks."""
        sessions = self.feasible.witness
        assert sessions is not None
        history = self.feasible.request.completed_sessions
        # History comes from the request; a planner need not echo it.
        good = assess(self.feasible, Attempt("feasible", sessions), 1.5)
        self.assertTrue(good.complete_valid)
        self.assertTrue(good.correct_status)
        self.assertEqual(good.moved_sessions, 0)
        self.assertTrue(good.recorded_completed_work)
        self.assertTrue(good.completed_work_preserved)
        overwrite = assess(
            self.feasible, Attempt("feasible", (*sessions[:-1], history[0])), 1.5
        )
        self.assertFalse(overwrite.completed_work_preserved)
        for attempt in (
            Attempt("feasible", sessions[:-1]),
            Attempt("feasible", (*sessions[:-1], history[0])),
        ):
            with self.subTest(attempt=attempt):
                bad = assess(self.feasible, attempt, 1.5)
                self.assertFalse(bad.complete_valid)
                self.assertTrue(bad.false_valid_claim)
                self.assertFalse(bad.correct_status)

    def test_infeasible_and_unresolved_have_separate_scores(self) -> None:
        """A timeout is unsuccessful even on an infeasible case."""
        proven = assess(self.infeasible, Attempt("infeasible"), 1)
        timeout = assess(self.infeasible, Attempt("unresolved"), 2)
        self.assertTrue(proven.correct_status)
        self.assertFalse(timeout.correct_status)
        self.assertIsNone(timeout.moved_sessions)
        totals = summary((proven, timeout))
        self.assertEqual(totals["feasibility_status_accuracy"], 0.5)
        self.assertIsNone(totals["feasible_plan_success_rate"])
        self.assertEqual(totals["latency_ms_p95"], 2)

    def test_repeated_local_hour_keeps_an_unchanged_block(self) -> None:
        """Measure changes by instant when the model returns repeated local times."""
        case = next(
            case for case in evaluation_cases() if case.family == "clock_change"
        )
        assert case.witness is not None
        zone = ZoneInfo(case.request.timezone)
        plan = tuple(
            replace(
                session,
                start=session.start.astimezone(zone),
                end=session.end.astimezone(zone),
            )
            for session in case.witness
        )
        result = assess(case, Attempt("feasible", plan), 1)
        self.assertTrue(result.complete_valid)
        self.assertEqual(result.moved_sessions, 1)

    def test_development_run_uses_fixed_scenarios(self) -> None:
        """Exercise both real solver outcomes using the development split."""
        cases = tuple(
            case for case in evaluation_cases() if case.split == "development"
        )
        totals = summary(run_cases(cases))
        self.assertEqual(totals["cases"], 20)
        self.assertEqual(totals["correct_status"], 20)
        self.assertEqual(totals["false_valid_claims"], 0)
        self.assertEqual(totals["model_calls"], 0)
        self.assertEqual(totals["tool_calls"], 20)

    def test_openrouter_uses_one_call_and_excludes_gold_labels(self) -> None:
        """Send only confirmed inputs and read structured output plus usage."""
        sessions = self.feasible.witness
        assert sessions is not None
        history = self.feasible.request.completed_sessions
        output = {
            "status": "feasible",
            "sessions": [
                {
                    "task_id": session.task_id,
                    "start": session.start.isoformat(),
                    "end": session.end.isoformat(),
                }
                for session in sessions
            ],
            "completed_sessions": [
                {
                    "task_id": session.task_id,
                    "start": session.start.isoformat(),
                    "end": session.end.isoformat(),
                }
                for session in history
            ],
        }
        response = httpx2.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(output)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 30, "cost": 0.001},
            },
            request=httpx2.Request("POST", OPENROUTER_URL),
        )
        with patch(
            "evaluation.scheduling.run.post_within_deadline", return_value=response
        ) as post:
            attempt = openrouter_attempt(
                self.feasible, model="example/fake", api_key="fixture"
            )
        post.assert_called_once()
        payload = post.call_args.kwargs["json"]
        data = json.loads(payload["messages"][1]["content"])
        self.assertEqual(set(data), {"request", "previous_sessions"})
        self.assertEqual(len(data["request"]["completed_sessions"]), len(history))
        self.assertNotIn(self.feasible.evidence, payload["messages"][1]["content"])
        self.assertEqual(attempt.sessions, sessions)
        self.assertEqual(attempt.model_calls, 1)
        self.assertEqual(
            attempt.usage,
            {"prompt_tokens": 100, "completion_tokens": 30, "cost": 0.001},
        )
        self.assertTrue(assess(self.feasible, attempt, 2).complete_valid)

    def test_model_failure_modes_are_counted_without_retrying(self) -> None:
        """Represent timeouts, throttling, and malformed JSON as failed attempts."""
        request = httpx2.Request("POST", OPENROUTER_URL)
        cases = (
            (httpx2.ReadTimeout("timeout"), "unresolved", "provider_timeout"),
            (httpx2.ConnectError("unavailable"), "error", "provider_unavailable"),
            (httpx2.Response(429, request=request), "error", "http_429"),
            (
                httpx2.Response(200, request=request, text="invalid"),
                "invalid",
                "invalid_response",
            ),
        )
        for value, status, failure in cases:
            with (
                self.subTest(status=status, failure=failure),
                patch(
                    "evaluation.scheduling.run.post_within_deadline",
                    side_effect=value if isinstance(value, Exception) else None,
                    return_value=value,
                ) as post,
            ):
                result = openrouter_attempt(
                    self.feasible, model="example/fake", api_key="fixture"
                )
                self.assertEqual(result.status, status)
                self.assertEqual(result.failure, failure)
                self.assertEqual(result.model_calls, 1)
                post.assert_called_once()

    def test_cli_records_missing_credentials_without_a_model_request(self) -> None:
        """Write solver results when the model baseline is unavailable."""
        with TemporaryDirectory() as folder:
            output = Path(folder) / "benchmark.json"
            with (
                patch.dict("os.environ", {"OPENROUTER_API_KEY": ""}),
                patch("evaluation.scheduling.run.post_within_deadline") as post,
            ):
                self.assertEqual(
                    main(
                        (
                            "--split",
                            "development",
                            "--baseline-model",
                            "example/fake",
                            "--output",
                            str(output),
                        )
                    ),
                    0,
                )
            post.assert_not_called()
            report = json.loads(output.read_text())
        self.assertEqual(report["solver"]["summary"]["development"]["cases"], 20)
        self.assertEqual(report["baseline"]["status"], "not_run")
        self.assertIn("OPENROUTER_API_KEY", report["baseline"]["reason"])

    def test_cli_reports_a_configured_baseline_and_runtime(self) -> None:
        """Record the exact benchmark setup and score 20 mocked model calls."""
        output = io.StringIO()
        with (
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "fixture-key"}),
            patch(
                "evaluation.scheduling.run.openrouter_attempt",
                return_value=Attempt("unresolved", model_calls=1),
            ) as model,
            redirect_stdout(output),
        ):
            self.assertEqual(
                main(("--split", "development", "--baseline-model", "example/fake")),
                0,
            )
        report = json.loads(output.getvalue())
        self.assertIn("python_version", report["runtime"])
        self.assertIn("ortools_version", report["runtime"])
        self.assertEqual(model.call_count, 20)
        self.assertEqual(report["baseline"]["model"], "example/fake")
        self.assertEqual(report["baseline"]["overall"]["model_calls"], 20)
        self.assertEqual(report["baseline"]["overall"]["correct_status"], 0)
        self.assertNotIn("fixture-key", output.getvalue())

    def test_invalid_completed_timestamps_do_not_escape_scoring(self) -> None:
        """Treat a malformed history as an unsuccessful preservation attempt."""
        sessions = self.feasible.witness
        assert sessions is not None
        block = sessions[0]
        naive = replace(block, start=block.start.replace(tzinfo=None))
        result = assess(self.feasible, Attempt("feasible", (naive, *sessions[1:])), 1)
        self.assertFalse(result.completed_work_preserved)
        self.assertTrue(result.false_valid_claim)
