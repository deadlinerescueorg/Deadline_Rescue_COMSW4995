"""Tests for the OpenRouter tool-calling client and its error mapping."""

import json
import unittest
from collections.abc import Mapping
from unittest.mock import patch

import httpx2

from agent.llm import (
    CHAT_REASONING_TOKENS,
    MAX_OUTPUT_TOKENS,
    ChatCompletionsModel,
    ModelError,
    ModelErrorKind,
    model_from_env,
)
from agent.providers import GEMINI, GEMINI_URL, OPENROUTER_URL

REQUEST = httpx2.Request("POST", OPENROUTER_URL)
TOOLS = [{"type": "function", "function": {"name": "get_workspace", "parameters": {}}}]


def completion(message: Mapping[str, object], usage: bool = True) -> httpx2.Response:
    """Build a provider response carrying one assistant message."""
    body: dict[str, object] = {"choices": [{"message": message}]}
    if usage:
        body["usage"] = {"prompt_tokens": 12, "completion_tokens": 3}
    return httpx2.Response(200, request=REQUEST, json=body)


class ChatCompletionsModelTests(unittest.TestCase):
    """Exercise request construction and response parsing with a mocked transport."""

    def setUp(self) -> None:
        """Create a client with a placeholder credential."""
        self.model = ChatCompletionsModel(api_key="test-key", model="vendor/model:free")

    def test_sends_tools_and_parses_tool_calls(self) -> None:
        """Tool calls come back with raw JSON arguments and usage counts."""
        message = {
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "get_workspace", "arguments": "{}"},
                }
            ],
        }
        with patch(
            "agent.llm.post_within_deadline", return_value=completion(message)
        ) as post:
            reply = self.model.complete([{"role": "user", "content": "hi"}], TOOLS)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "vendor/model:free")
        self.assertEqual(payload["tools"], TOOLS)
        self.assertEqual(payload["tool_choice"], "auto")
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(
            post.call_args.kwargs["headers"], {"Authorization": "Bearer test-key"}
        )
        self.assertEqual(reply.content, "")
        self.assertEqual(reply.tool_calls[0].name, "get_workspace")
        self.assertEqual(reply.tool_calls[0].arguments, "{}")
        assert reply.usage is not None
        self.assertEqual(reply.usage.prompt_tokens, 12)

    def test_plain_reply_without_tools_or_usage(self) -> None:
        """A text reply omits tool fields from the request when none are given."""
        response = completion({"content": "Hello"}, usage=False)
        with patch("agent.llm.post_within_deadline", return_value=response) as post:
            reply = self.model.complete([{"role": "user", "content": "hi"}], [])
        self.assertNotIn("tools", post.call_args.kwargs["json"])
        self.assertEqual(reply.content, "Hello")
        self.assertEqual(reply.tool_calls, ())
        self.assertIsNone(reply.usage)

    def test_finish_reason_is_kept_on_the_reply(self) -> None:
        """The provider's finish_reason reaches the reply for evaluation reports."""
        body = {"choices": [{"message": {"content": "Hi"}, "finish_reason": "stop"}]}
        response = httpx2.Response(200, request=REQUEST, json=body)
        with patch("agent.llm.post_within_deadline", return_value=response):
            reply = self.model.complete([{"role": "user", "content": "hi"}], [])
        self.assertEqual(reply.finish_reason, "stop")

    def test_failures_map_to_error_kinds(self) -> None:
        """Transport, status and parsing failures become typed model errors."""
        cases: list[tuple[object, ModelErrorKind, bool]] = [
            (httpx2.ReadTimeout("slow"), ModelErrorKind.TIMEOUT, True),
            (httpx2.ConnectError("down"), ModelErrorKind.UNAVAILABLE, True),
            (httpx2.Response(429, request=REQUEST), ModelErrorKind.RATE_LIMITED, True),
            (httpx2.Response(503, request=REQUEST), ModelErrorKind.UNAVAILABLE, True),
            (httpx2.Response(401, request=REQUEST), ModelErrorKind.KEY_REJECTED, False),
            (httpx2.Response(402, request=REQUEST), ModelErrorKind.REJECTED, False),
            (httpx2.Response(404, request=REQUEST), ModelErrorKind.REJECTED, False),
            (
                httpx2.Response(200, request=REQUEST, text="not json"),
                ModelErrorKind.MALFORMED,
                True,
            ),
            (
                httpx2.Response(200, request=REQUEST, json={"choices": []}),
                ModelErrorKind.MALFORMED,
                True,
            ),
        ]
        for outcome, kind, retryable in cases:
            with self.subTest(kind=kind, outcome=repr(outcome)):
                mock = (
                    {"side_effect": outcome}
                    if isinstance(outcome, Exception)
                    else {"return_value": outcome}
                )
                with (
                    patch("agent.llm.post_within_deadline", **mock),
                    self.assertRaises(ModelError) as caught,
                ):
                    self.model.complete([], [])
                self.assertEqual(caught.exception.kind, kind)
                self.assertEqual(caught.exception.retryable, retryable)
                self.assertNotIn("test-key", caught.exception.detail)

    def test_rejects_oversized_tool_arguments(self) -> None:
        """Arguments beyond the size cap are malformed rather than executed."""
        message = {
            "tool_calls": [
                {
                    "id": "call-1",
                    "function": {
                        "name": "parse_instructions",
                        "arguments": json.dumps({"text": "x" * 25_000}),
                    },
                }
            ]
        }
        with (
            patch("agent.llm.post_within_deadline", return_value=completion(message)),
            self.assertRaises(ModelError) as caught,
        ):
            self.model.complete([], [])
        self.assertEqual(caught.exception.kind, ModelErrorKind.MALFORMED)


class ProviderQuirkTests(unittest.TestCase):
    """Real providers vary: reasoning fields, content parts, 408 and Retry-After."""

    def setUp(self) -> None:
        """Create a client with a placeholder credential."""
        self.model = ChatCompletionsModel(api_key="test-key", model="vendor/model:free")

    def test_requests_bound_the_output_length(self) -> None:
        """Every request carries max_tokens."""
        with patch(
            "agent.llm.post_within_deadline", return_value=completion({"content": "x"})
        ) as post:
            self.model.complete([], [])
        self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], MAX_OUTPUT_TOKENS)

    def test_content_parts_are_joined(self) -> None:
        """A list of text parts becomes one string; other parts are ignored."""
        message = {
            "content": [
                {"type": "text", "text": "Hello "},
                {"type": "image_url", "image_url": {"url": "x"}},
                {"type": "text", "text": "there."},
            ]
        }
        with patch("agent.llm.post_within_deadline", return_value=completion(message)):
            reply = self.model.complete([], [])
        self.assertEqual(reply.content, "Hello there.")

    def test_reasoning_fields_are_kept_for_echoing(self) -> None:
        """Reasoning text and details come back so the loop can echo them."""
        details = [{"type": "reasoning.text", "text": "think"}]
        message = {
            "content": "ok",
            "reasoning": "think",
            "reasoning_details": details,
        }
        with patch("agent.llm.post_within_deadline", return_value=completion(message)):
            reply = self.model.complete([], [])
        self.assertEqual(
            reply.reasoning, {"reasoning": "think", "reasoning_details": details}
        )
        with patch(
            "agent.llm.post_within_deadline", return_value=completion({"content": "ok"})
        ):
            self.assertEqual(self.model.complete([], []).reasoning, {})

    def test_request_timeout_status_is_a_timeout(self) -> None:
        """HTTP 408 is retryable like a transport timeout."""
        with (
            patch(
                "agent.llm.post_within_deadline",
                return_value=httpx2.Response(408, request=REQUEST),
            ),
            self.assertRaises(ModelError) as caught,
        ):
            self.model.complete([], [])
        self.assertEqual(caught.exception.kind, ModelErrorKind.TIMEOUT)

    def test_retry_after_is_parsed_from_rate_limits(self) -> None:
        """Seconds and HTTP dates are read; junk is ignored."""
        cases: tuple[tuple[dict[str, str], float | None], ...] = (
            ({"Retry-After": "7"}, 7.0),
            ({"Retry-After": "2.5"}, 2.5),
            ({"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}, 0.0),
            ({"Retry-After": "soon"}, None),
            ({"Retry-After": "-4"}, None),
            ({}, None),
        )
        for headers, expected in cases:
            with self.subTest(headers=headers):
                response = httpx2.Response(429, request=REQUEST, headers=headers)
                with (
                    patch("agent.llm.post_within_deadline", return_value=response),
                    self.assertRaises(ModelError) as caught,
                ):
                    self.model.complete([], [])
                self.assertEqual(caught.exception.kind, ModelErrorKind.RATE_LIMITED)
                self.assertEqual(caught.exception.retry_after, expected)


class ModelFromEnvTests(unittest.TestCase):
    """Configuration comes only from the environment."""

    def test_requires_key_and_model(self) -> None:
        """Missing settings leave the agent unconfigured."""
        self.assertIsNone(model_from_env({}))
        self.assertIsNone(model_from_env({"OPENROUTER_API_KEY": "k"}))
        self.assertIsNone(model_from_env({"DEADLINE_AGENT_MODEL": "m"}))
        self.assertIsNone(
            model_from_env({"OPENROUTER_API_KEY": " ", "DEADLINE_AGENT_MODEL": "m"})
        )

    def test_builds_model_with_bounded_timeout(self) -> None:
        """A valid timeout is used and invalid ones fall back to the default."""
        base = {"OPENROUTER_API_KEY": "k", "DEADLINE_AGENT_MODEL": "vendor/m"}
        model = model_from_env(base | {"DEADLINE_AGENT_TIMEOUT": "12"})
        assert model is not None
        self.assertEqual(model.name, "vendor/m")
        self.assertEqual(model._timeout, 12.0)
        for bad in ("abc", "0", "-3", "1000"):
            with self.subTest(timeout=bad):
                fallback = model_from_env(base | {"DEADLINE_AGENT_TIMEOUT": bad})
                assert fallback is not None
                self.assertEqual(fallback._timeout, 30.0)


class NullFieldTests(unittest.TestCase):
    """Some OpenAI-compatible providers send null for absent lists."""

    def test_null_tool_calls_and_usage_fields(self) -> None:
        """Null tool_calls and usage counts parse as empty and None."""
        response = httpx2.Response(
            200,
            request=REQUEST,
            json={
                "choices": [{"message": {"content": "hi", "tool_calls": None}}],
                "usage": {"prompt_tokens": None, "completion_tokens": None},
            },
        )
        model = ChatCompletionsModel(api_key="k", model="m")
        with patch("agent.llm.post_within_deadline", return_value=response):
            reply = model.complete([], [])
        self.assertEqual((reply.content, reply.tool_calls), ("hi", ()))


def truncated(message: Mapping[str, object]) -> httpx2.Response:
    """A provider response whose generation hit the output cap."""
    body = {"choices": [{"message": message, "finish_reason": "length"}]}
    return httpx2.Response(200, request=REQUEST, json=body)


class OutputBudgetTests(unittest.TestCase):
    """Reasoning models spend the cap thinking; a cut-off reply is never usable."""

    def setUp(self) -> None:
        """Create an OpenRouter client with a placeholder credential."""
        self.model = ChatCompletionsModel(api_key="test-key", model="vendor/model:free")

    def test_the_budget_leaves_room_for_reasoning(self) -> None:
        """Gemini spent a 2048 cap on hidden reasoning and cut every reply."""
        self.assertGreaterEqual(MAX_OUTPUT_TOKENS, 8192)
        self.assertLess(CHAT_REASONING_TOKENS, MAX_OUTPUT_TOKENS)

    def test_only_openrouter_gets_the_reasoning_field(self) -> None:
        """OpenRouter caps reasoning separately; Gemini's endpoint must not see it."""
        gemini = ChatCompletionsModel(
            api_key="test-key", model="gemini-3-flash-preview", provider=GEMINI
        )
        bodies = {}
        for name, model in (("openrouter", self.model), ("gemini", gemini)):
            with patch(
                "agent.llm.post_within_deadline",
                return_value=completion({"content": "x"}),
            ) as post:
                model.complete([], [])
            bodies[name] = post.call_args.kwargs["json"]
        self.assertEqual(
            bodies["openrouter"]["reasoning"], {"max_tokens": CHAT_REASONING_TOKENS}
        )
        self.assertNotIn("reasoning", bodies["gemini"])
        self.assertEqual(GEMINI_URL, gemini.provider.url)

    def test_a_cut_off_reply_is_a_token_limit_error(self) -> None:
        """Text that stopped mid-sentence is refused, not returned as complete."""
        cut = truncated({"content": "I am writing to request an extension for"})
        with (
            patch("agent.llm.post_within_deadline", return_value=cut),
            self.assertRaises(ModelError) as caught,
        ):
            self.model.complete([], [])
        self.assertIs(caught.exception.kind, ModelErrorKind.TRUNCATED)
        self.assertIn("cut off", caught.exception.detail)
        self.assertFalse(caught.exception.retryable)

    def test_reasoning_that_used_the_whole_budget_is_a_token_limit_error(self) -> None:
        """A long reasoning-only reply with no content is also a token limit."""
        thinking = truncated({"content": None, "reasoning": "step " * 5000})
        with (
            patch("agent.llm.post_within_deadline", return_value=thinking),
            self.assertRaises(ModelError) as caught,
        ):
            self.model.complete([], [])
        self.assertIs(caught.exception.kind, ModelErrorKind.TRUNCATED)

    def test_a_long_reasoning_reply_that_finished_is_kept(self) -> None:
        """Reasoning is not the problem; only a cut-off answer is."""
        done = completion({"content": "Done.", "reasoning": "step " * 5000})
        with patch("agent.llm.post_within_deadline", return_value=done):
            reply = self.model.complete([], [])
        self.assertEqual(reply.content, "Done.")
