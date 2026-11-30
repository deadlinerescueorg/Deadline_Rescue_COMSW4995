"""Tests for the OpenRouter tool-calling client and its error mapping."""

import json
import unittest
from collections.abc import Mapping
from unittest.mock import patch

import httpx2

from agent.llm import (
    OPENROUTER_URL,
    ModelError,
    ModelErrorKind,
    OpenRouterModel,
    model_from_env,
)

REQUEST = httpx2.Request("POST", OPENROUTER_URL)
TOOLS = [{"type": "function", "function": {"name": "get_workspace", "parameters": {}}}]


def completion(message: Mapping[str, object], usage: bool = True) -> httpx2.Response:
    """Build a provider response carrying one assistant message."""
    body: dict[str, object] = {"choices": [{"message": message}]}
    if usage:
        body["usage"] = {"prompt_tokens": 12, "completion_tokens": 3}
    return httpx2.Response(200, request=REQUEST, json=body)


class OpenRouterModelTests(unittest.TestCase):
    """Exercise request construction and response parsing with a mocked transport."""

    def setUp(self) -> None:
        """Create a client with a placeholder credential."""
        self.model = OpenRouterModel(api_key="test-key", model="vendor/model:free")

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
        with patch("agent.llm.httpx2.post", return_value=completion(message)) as post:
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
        with patch("agent.llm.httpx2.post", return_value=response) as post:
            reply = self.model.complete([{"role": "user", "content": "hi"}], [])
        self.assertNotIn("tools", post.call_args.kwargs["json"])
        self.assertEqual(reply.content, "Hello")
        self.assertEqual(reply.tool_calls, ())
        self.assertIsNone(reply.usage)

    def test_failures_map_to_error_kinds(self) -> None:
        """Transport, status and parsing failures become typed model errors."""
        cases: list[tuple[object, ModelErrorKind, bool]] = [
            (httpx2.ReadTimeout("slow"), ModelErrorKind.TIMEOUT, True),
            (httpx2.ConnectError("down"), ModelErrorKind.UNAVAILABLE, True),
            (httpx2.Response(429, request=REQUEST), ModelErrorKind.RATE_LIMITED, True),
            (httpx2.Response(503, request=REQUEST), ModelErrorKind.UNAVAILABLE, True),
            (httpx2.Response(401, request=REQUEST), ModelErrorKind.REJECTED, False),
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
                    patch("agent.llm.httpx2.post", **mock),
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
            patch("agent.llm.httpx2.post", return_value=completion(message)),
            self.assertRaises(ModelError) as caught,
        ):
            self.model.complete([], [])
        self.assertEqual(caught.exception.kind, ModelErrorKind.MALFORMED)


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
        model = OpenRouterModel(api_key="k", model="m")
        with patch("agent.llm.httpx2.post", return_value=response):
            reply = model.complete([], [])
        self.assertEqual((reply.content, reply.tool_calls), ("hi", ()))
