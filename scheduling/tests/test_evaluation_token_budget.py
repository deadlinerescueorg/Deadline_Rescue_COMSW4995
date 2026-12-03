"""Tests for the baseline's completion budget and its token-limit failure.

A reasoning model can spend its whole ``max_tokens`` budget thinking and
return no answer. That is a cap, not a planning failure, so the baseline sends
one explicit budget and reasoning cap to every model and records
``finish_reason: length`` as its own ``token_limit`` failure. All responses
are mocked; no request leaves the process.
"""

import io
import json
import unittest
from contextlib import redirect_stdout
from typing import Any
from unittest.mock import patch

import httpx2

from agent.providers import GEMINI, OPENROUTER, Provider
from evaluation.scheduling.cases import evaluation_cases
from evaluation.scheduling.run import (
    BASELINE_MAX_TOKENS,
    BASELINE_REASONING,
    main,
    openrouter_attempt,
    repair_attempt,
)


def _response(
    provider: Provider,
    *,
    content: str | None,
    finish_reason: str,
    completion_tokens: int = 5,
) -> httpx2.Response:
    """Build a chat-completion response with an explicit finish reason."""
    return httpx2.Response(
        200,
        json={
            "choices": [
                {"message": {"content": content}, "finish_reason": finish_reason}
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": completion_tokens},
        },
        request=httpx2.Request("POST", provider.url),
    )


class TokenBudgetTests(unittest.TestCase):
    """The budget is explicit, shared and visible in every report."""

    def setUp(self) -> None:
        """Use one feasible case."""
        self.case = next(case for case in evaluation_cases() if case.family == "busy")

    def _body(self, provider: Provider) -> dict[str, Any]:
        """Return the request body sent for one single-shot attempt."""
        with patch(
            "evaluation.scheduling.run.post_within_deadline",
            return_value=_response(provider, content="{}", finish_reason="stop"),
        ) as post:
            openrouter_attempt(self.case, model="m", api_key="key", provider=provider)
        body: dict[str, Any] = post.call_args.kwargs["json"]
        return body

    def test_budget_leaves_room_for_the_answer(self) -> None:
        """The completion budget is well above the old 4,096 and the reasoning cap."""
        self.assertGreaterEqual(BASELINE_MAX_TOKENS, 32768)
        self.assertLess(BASELINE_REASONING["max_tokens"], BASELINE_MAX_TOKENS // 2)

    def test_openrouter_request_caps_reasoning(self) -> None:
        """OpenRouter gets max_tokens plus its documented reasoning parameter."""
        body = self._body(OPENROUTER)
        self.assertEqual(body["max_tokens"], BASELINE_MAX_TOKENS)
        self.assertEqual(body["reasoning"], BASELINE_REASONING)

    def test_other_providers_do_not_get_the_openrouter_parameter(self) -> None:
        """Gemini's endpoint has no ``reasoning`` field, so it is not sent."""
        body = self._body(GEMINI)
        self.assertEqual(body["max_tokens"], BASELINE_MAX_TOKENS)
        self.assertNotIn("reasoning", body)

    def test_length_with_no_content_is_a_token_limit(self) -> None:
        """Reasoning exhausted the budget: null content is not invalid_response."""
        with patch(
            "evaluation.scheduling.run.post_within_deadline",
            return_value=_response(
                OPENROUTER,
                content=None,
                finish_reason="length",
                completion_tokens=BASELINE_MAX_TOKENS,
            ),
        ):
            attempt = openrouter_attempt(self.case, model="m", api_key="key")
        self.assertEqual(attempt.failure, "token_limit")
        self.assertEqual(attempt.status, "invalid")
        self.assertEqual(attempt.model_calls, 1)
        assert attempt.usage is not None
        self.assertEqual(attempt.usage["completion_tokens"], BASELINE_MAX_TOKENS)

    def test_truncated_content_is_a_token_limit(self) -> None:
        """A cut-off answer is a token limit, not a parse failure."""
        with patch(
            "evaluation.scheduling.run.post_within_deadline",
            return_value=_response(
                OPENROUTER, content='{"status": "feas', finish_reason="length"
            ),
        ):
            attempt = openrouter_attempt(self.case, model="m", api_key="key")
        self.assertEqual(attempt.failure, "token_limit")

    def test_null_content_without_length_stays_invalid_response(self) -> None:
        """Empty content for another reason (a refusal) is still invalid."""
        with patch(
            "evaluation.scheduling.run.post_within_deadline",
            return_value=_response(OPENROUTER, content=None, finish_reason="stop"),
        ):
            attempt = openrouter_attempt(self.case, model="m", api_key="key")
        self.assertEqual(attempt.failure, "invalid_response")

    def test_repair_does_not_retry_a_token_limit(self) -> None:
        """There is no plan to give feedback on, so one request is made."""
        with patch(
            "evaluation.scheduling.run.post_within_deadline",
            return_value=_response(OPENROUTER, content=None, finish_reason="length"),
        ) as post:
            attempt = repair_attempt(self.case, model="m", api_key="key")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(attempt.failure, "token_limit")
        assert attempt.first is not None
        self.assertEqual(attempt.first.failure, "token_limit")

    def test_report_records_the_budget(self) -> None:
        """The report JSON carries max_tokens and the reasoning setting."""
        output = io.StringIO()
        with (
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "fixture-key"}),
            patch(
                "evaluation.scheduling.run.post_within_deadline",
                return_value=_response(
                    OPENROUTER, content=None, finish_reason="length"
                ),
            ),
            redirect_stdout(output),
        ):
            code = main(
                (
                    "--split",
                    "development",
                    "--provider",
                    "openrouter",
                    "--baseline-model",
                    "example/fake",
                )
            )
        self.assertEqual(code, 0)
        baseline = json.loads(output.getvalue())["baseline"]
        self.assertEqual(baseline["max_tokens"], BASELINE_MAX_TOKENS)
        self.assertEqual(baseline["reasoning"], BASELINE_REASONING)
        self.assertTrue(all(c["failure"] == "token_limit" for c in baseline["cases"]))
