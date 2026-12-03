"""Tests for the repair-loop LLM baseline and baseline pacing.

The repair loop sends the single-shot request, then returns the validator's
violations to the model verbatim and lets it retry up to ``REPAIR_RETRIES``
times. All model responses here are mocked; no request leaves the process.
"""

import io
import json
import unittest
from collections.abc import Sequence
from contextlib import redirect_stdout
from typing import Any
from unittest.mock import MagicMock, patch

import httpx2

from agent.providers import OPENROUTER
from evaluation.scheduling.cases import Scenario, evaluation_cases
from evaluation.scheduling.run import (
    RATE_LIMIT_RETRIES,
    REPAIR_RETRIES,
    Attempt,
    Channel,
    Pacer,
    assess,
    main,
    openrouter_attempt,
    repair_attempt,
)
from scheduling.models import Session


def _plan(status: str, sessions: Sequence[Session]) -> str:
    """Serialize a model plan exactly as the prompt asks for it."""
    return json.dumps(
        {
            "status": status,
            "sessions": [
                {
                    "task_id": block.task_id,
                    "start": block.start.isoformat(),
                    "end": block.end.isoformat(),
                }
                for block in sessions
            ],
        }
    )


def _reply(content: str) -> httpx2.Response:
    """Wrap model text in an OpenRouter chat-completion response."""
    return httpx2.Response(
        200,
        json={
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
        request=httpx2.Request("POST", OPENROUTER.url),
    )


class RepairLoopTests(unittest.TestCase):
    """Feed validator findings back to the model and score every attempt."""

    def setUp(self) -> None:
        """Use a feasible case with recorded history and a known witness."""
        self.case: Scenario = next(
            case for case in evaluation_cases() if case.family == "progress"
        )
        assert self.case.witness is not None
        self.witness = self.case.witness
        self.short = self.witness[:-1]

    def _run(self, *responses: httpx2.Response | Exception) -> tuple[Attempt, Any]:
        """Run the repair loop against queued mocked responses."""
        with patch(
            "evaluation.scheduling.run.post_within_deadline",
            side_effect=list(responses),
        ) as post:
            attempt = repair_attempt(self.case, model="example/fake", api_key="key")
        return attempt, post

    def test_k_is_two_retries(self) -> None:
        """The documented repair budget is two retries after the first plan."""
        self.assertEqual(REPAIR_RETRIES, 2)

    def test_violations_are_returned_verbatim_until_the_plan_is_valid(self) -> None:
        """A plan missing a block gets the validator's finding, then succeeds."""
        attempt, post = self._run(
            _reply(_plan("feasible", self.short)),
            _reply(_plan("feasible", self.witness)),
        )
        self.assertEqual(post.call_count, 2)
        first, second = (call.kwargs["json"] for call in post.call_args_list)
        # The first request is byte-for-byte the single-shot request.
        with patch(
            "evaluation.scheduling.run.post_within_deadline",
            return_value=_reply(_plan("feasible", self.witness)),
        ) as single:
            openrouter_attempt(self.case, model="example/fake", api_key="key")
        self.assertEqual(first["messages"], single.call_args.kwargs["json"]["messages"])
        self.assertEqual(second["messages"][:2], first["messages"])
        self.assertEqual(second["messages"][2]["role"], "assistant")
        self.assertEqual(
            second["messages"][2]["content"], _plan("feasible", self.short)
        )
        feedback = second["messages"][3]
        self.assertEqual(feedback["role"], "user")
        reported = json.loads(feedback["content"].split("\n", 1)[1])
        self.assertIn(
            {
                "code": "effort",
                "task_id": self.short[0].task_id,
                "day": None,
                "prerequisite_id": None,
            },
            reported,
        )
        self.assertEqual(attempt.attempts, 2)
        self.assertEqual(attempt.model_calls, 2)
        self.assertEqual(attempt.usage, {"prompt_tokens": 20, "completion_tokens": 10})
        self.assertIsNotNone(attempt.first)
        assert attempt.first is not None
        self.assertFalse(assess(self.case, attempt.first, 1).complete_valid)
        self.assertTrue(assess(self.case, attempt, 1).complete_valid)

    def test_stops_after_k_retries(self) -> None:
        """A model that never repairs its plan uses exactly 1 + K requests."""
        attempt, post = self._run(
            *(_reply(_plan("feasible", self.short)) for _ in range(5))
        )
        self.assertEqual(post.call_count, 1 + REPAIR_RETRIES)
        self.assertEqual(attempt.attempts, 1 + REPAIR_RETRIES)
        self.assertEqual(attempt.model_calls, 1 + REPAIR_RETRIES)
        self.assertFalse(assess(self.case, attempt, 1).complete_valid)

    def test_unreadable_output_gets_the_parse_error_back(self) -> None:
        """An invalid JSON object is reported and retried like a violation."""
        attempt, post = self._run(
            _reply("not json"), _reply(_plan("feasible", self.witness))
        )
        self.assertEqual(post.call_count, 2)
        feedback = post.call_args_list[1].kwargs["json"]["messages"][3]["content"]
        self.assertIn("not a valid plan object", feedback)
        assert attempt.first is not None
        self.assertEqual(attempt.first.failure, "invalid_response")
        self.assertTrue(assess(self.case, attempt, 1).complete_valid)

    def test_overwritten_history_is_reported(self) -> None:
        """Scheduling over recorded completed work is fed back as well."""
        history = self.case.request.completed_sessions
        clash = (*self.short, history[0])
        _, post = self._run(
            _reply(_plan("feasible", clash)), _reply(_plan("feasible", self.witness))
        )
        feedback = post.call_args_list[1].kwargs["json"]["messages"][3]["content"]
        reported = json.loads(feedback.split("\n", 1)[1])
        self.assertIn("completed_session_overlap", {item["code"] for item in reported})

    def test_status_claims_and_provider_failures_are_not_retried(self) -> None:
        """Without a plan to validate there is no runtime evidence to return."""
        request = httpx2.Request("POST", OPENROUTER.url)
        for value in (
            _reply(_plan("infeasible", ())),
            _reply(_plan("unresolved", ())),
            httpx2.Response(429, request=request),
            httpx2.ReadTimeout("slow"),
        ):
            with self.subTest(value=value):
                attempt, post = self._run(value)
                self.assertEqual(post.call_count, 1)
                self.assertEqual(attempt.attempts, 1)

    def test_provider_failure_on_a_retry_scores_the_last_reply(self) -> None:
        """A failed retry keeps the last plan that arrived, and says so.

        Scoring the case as a provider error would hide the invalid plan the
        model last presented, so a false valid claim would go uncounted.
        """
        request = httpx2.Request("POST", OPENROUTER.url)
        attempt, post = self._run(
            _reply(_plan("feasible", self.short)), httpx2.Response(503, request=request)
        )
        self.assertEqual(post.call_count, 2)
        self.assertEqual(attempt.attempts, 2)
        self.assertEqual(attempt.model_calls, 2)
        self.assertEqual(attempt.status, "feasible")
        self.assertEqual(attempt.sessions, tuple(self.short))
        self.assertEqual(attempt.failure, "retry_http_503")
        self.assertEqual(attempt.usage, {"prompt_tokens": 10, "completion_tokens": 5})
        scored = assess(self.case, attempt, 1)
        self.assertTrue(scored.false_valid_claim)
        self.assertFalse(scored.complete_valid)

    def test_cli_repair_mode_reports_first_attempt_and_request_counts(self) -> None:
        """The repair report pairs single-shot (first attempt) and final scores."""
        output = io.StringIO()
        final = Attempt(
            "feasible",
            self.witness,
            model_calls=2,
            attempts=2,
            first=Attempt("feasible", self.witness, model_calls=1),
        )
        repaired = Attempt(
            "feasible",
            self.witness,
            model_calls=2,
            attempts=2,
            first=Attempt("feasible", self.short, model_calls=1),
        )
        with (
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "fixture-key"}),
            patch(
                "evaluation.scheduling.run.repair_attempt",
                side_effect=[repaired, *([final] * 19)],
            ) as model,
            redirect_stdout(output),
        ):
            code = main(
                (
                    "--split",
                    "development",
                    "--baseline-model",
                    "example/fake",
                    "--baseline-mode",
                    "repair",
                )
            )
        self.assertEqual(code, 0)
        self.assertEqual(model.call_count, 20)
        baseline = json.loads(output.getvalue())["baseline"]
        self.assertEqual(baseline["mode"], "repair")
        self.assertEqual(baseline["repair_retries"], 2)
        self.assertEqual(baseline["overall"]["model_calls"], 40)
        self.assertEqual(baseline["attempts"]["total"], 40)
        self.assertEqual(baseline["attempts"]["by_count"], {"2": 20})
        self.assertIn("first_attempt", baseline)
        self.assertEqual(baseline["first_attempt"]["overall"]["model_calls"], 20)
        self.assertEqual(baseline["cases"][0]["attempts"], 2)
        self.assertNotIn("fixture-key", output.getvalue())

    def test_cli_single_mode_is_the_default(self) -> None:
        """Without --baseline-mode the original single-shot baseline runs."""
        output = io.StringIO()
        with (
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "fixture-key"}),
            patch(
                "evaluation.scheduling.run.openrouter_attempt",
                return_value=Attempt("unresolved", model_calls=1),
            ) as single,
            patch("evaluation.scheduling.run.repair_attempt") as repair,
            redirect_stdout(output),
        ):
            main(("--split", "development", "--baseline-model", "example/fake"))
        self.assertEqual(single.call_count, 20)
        repair.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["baseline"]["mode"], "single")


class PacerTests(unittest.TestCase):
    """Space baseline requests so parallel runs stay under the rate limit."""

    def test_waits_only_for_the_remaining_interval(self) -> None:
        """The first call is free; later ones wait out the remaining interval."""
        now = [100.0]
        sleep = MagicMock(
            side_effect=lambda seconds: now.__setitem__(0, now[0] + seconds)
        )
        pacer = Pacer(10.0, sleep=sleep, clock=lambda: now[0])
        pacer.wait()
        sleep.assert_not_called()
        now[0] += 4.0
        pacer.wait()
        sleep.assert_called_once_with(6.0)
        now[0] += 12.0
        pacer.wait()
        self.assertEqual(sleep.call_count, 1)

    def test_zero_interval_never_sleeps(self) -> None:
        """The default pacing adds no delay."""
        sleep = MagicMock()
        pacer = Pacer(0.0, sleep=sleep)
        pacer.wait()
        pacer.wait()
        sleep.assert_not_called()


class RateLimitTests(unittest.TestCase):
    """A paced run waits out HTTP 429 instead of scoring it as a failure."""

    def test_429_is_retried_after_the_advertised_wait(self) -> None:
        """Retry-After is honoured and the retry is counted, not scored."""
        case = next(case for case in evaluation_cases() if case.family == "progress")
        assert case.witness is not None
        request = httpx2.Request("POST", OPENROUTER.url)
        limited = httpx2.Response(429, headers={"Retry-After": "7"}, request=request)
        sleep = MagicMock()
        pacer = Pacer(0.0, sleep=sleep)
        with patch(
            "evaluation.scheduling.run.post_within_deadline",
            side_effect=[limited, _reply(_plan("feasible", case.witness))],
        ) as post:
            attempt = openrouter_attempt(
                case,
                model="example/fake",
                api_key="key",
                channel=Channel(pacer=pacer),
            )
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(7.0)
        self.assertEqual(pacer.rate_limited, 1)
        self.assertEqual(attempt.model_calls, 1)
        self.assertTrue(assess(case, attempt, 1).complete_valid)

    def test_persistent_429_is_reported_after_bounded_retries(self) -> None:
        """After RATE_LIMIT_RETRIES waits the 429 is recorded as before."""
        case = next(case for case in evaluation_cases() if case.family == "progress")
        request = httpx2.Request("POST", OPENROUTER.url)
        sleep = MagicMock()
        pacer = Pacer(0.0, sleep=sleep)
        with patch(
            "evaluation.scheduling.run.post_within_deadline",
            return_value=httpx2.Response(429, request=request),
        ) as post:
            attempt = openrouter_attempt(
                case,
                model="example/fake",
                api_key="key",
                channel=Channel(pacer=pacer),
            )
        self.assertEqual(post.call_count, 1 + RATE_LIMIT_RETRIES)
        self.assertEqual(attempt.failure, "http_429")
