"""Gemini through the OpenAI-compatible endpoint, over a mocked transport.

The fixture ``fixtures/gemini_tool_calls.json`` has the shape Gemini 3 returns
for a parallel tool call (the signature itself is synthetic): only the first
call carries ``extra_content.google.thought_signature``, the message has no
``content`` key and ids look like ``function-call-<hex>``. No test here touches
the network.
"""

import json
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import patch

import httpx2

from agent.llm import ChatCompletionsModel, ModelError, ModelErrorKind, model_from_env
from agent.providers import GEMINI

FIXTURE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "gemini_tool_calls.json").read_text()
)
SIGNATURE: str = FIXTURE["choices"][0]["message"]["tool_calls"][0]["extra_content"][
    "google"
]["thought_signature"]
TOOLS = [{"type": "function", "function": {"name": "get_workspace", "parameters": {}}}]
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"


def serve(
    status: int = 200,
    body: object = FIXTURE,
    headers: Mapping[str, str] | None = None,
) -> tuple[httpx2.MockTransport, list[httpx2.Request]]:
    """Return a transport answering every request, and the requests it saw."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(status, json=body, headers=dict(headers or {}))

    return httpx2.MockTransport(handler), seen


def gemini(
    transport: httpx2.MockTransport, timeout_seconds: float = 30.0
) -> ChatCompletionsModel:
    """Build a Gemini client over ``transport``."""
    return ChatCompletionsModel(
        provider=GEMINI,
        api_key="gem-key",
        model="gemini-3-flash-preview",
        transport=transport,
        timeout_seconds=timeout_seconds,
    )


class RequestTests(unittest.TestCase):
    """What goes over the wire to Google."""

    def test_posts_to_the_allowlisted_url_with_a_bearer_key(self) -> None:
        """URL, auth header, model and tool fields follow the OpenAI format."""
        transport, seen = serve()
        gemini(transport).complete([{"role": "user", "content": "hi"}], TOOLS)
        (request,) = seen
        self.assertEqual(str(request.url), GEMINI_URL)
        self.assertEqual(request.headers["Authorization"], "Bearer gem-key")
        body = json.loads(request.content)
        self.assertEqual(body["model"], "gemini-3-flash-preview")
        self.assertEqual(body["tools"], TOOLS)
        self.assertEqual(body["tool_choice"], "auto")
        self.assertEqual(body["temperature"], 0)

    def test_history_is_sent_unchanged_including_extra_content(self) -> None:
        """A replayed assistant message keeps the signature byte for byte."""
        replay = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "function-call-8f3a2c1d",
                    "type": "function",
                    "function": {"name": "get_workspace", "arguments": "{}"},
                    "extra_content": {"google": {"thought_signature": SIGNATURE}},
                }
            ],
        }
        transport, seen = serve()
        gemini(transport).complete([{"role": "user", "content": "hi"}, replay], TOOLS)
        self.assertEqual(json.loads(seen[0].content)["messages"][1], replay)

    def test_total_deadline_is_enforced(self) -> None:
        """Gemini calls go through ``post_within_deadline`` like OpenRouter's."""
        transport, _ = serve()
        with patch(
            "agent.llm.post_within_deadline",
            return_value=httpx2.Response(
                200, json=FIXTURE, request=httpx2.Request("POST", GEMINI_URL)
            ),
        ) as post:
            gemini(transport, timeout_seconds=12.0).complete([], TOOLS)
        self.assertEqual(post.call_args.args[0], GEMINI_URL)
        limits = post.call_args.kwargs["limits"]
        self.assertEqual((limits.phase_seconds, limits.total_seconds), (12.0, 12.0))


class ResponseTests(unittest.TestCase):
    """Parsing the recorded Gemini 3 response shape."""

    def test_tool_calls_keep_their_thought_signature(self) -> None:
        """The signature rides on the first call; the second has none."""
        transport, _ = serve()
        reply = gemini(transport).complete([], TOOLS)
        first, second = reply.tool_calls
        self.assertEqual(
            (first.id, first.name, first.arguments),
            ("function-call-8f3a2c1d", "get_workspace", "{}"),
        )
        self.assertEqual(
            first.extra_content, {"google": {"thought_signature": SIGNATURE}}
        )
        self.assertIsNone(second.extra_content)
        self.assertEqual(reply.content, "")

    def test_signature_is_not_in_the_repr(self) -> None:
        """Logging a tool call never prints the opaque signature."""
        transport, _ = serve()
        reply = gemini(transport).complete([], TOOLS)
        self.assertNotIn(SIGNATURE, repr(reply.tool_calls))
        self.assertNotIn(SIGNATURE, repr(reply))

    def test_usage_tolerates_gemini_shape(self) -> None:
        """Extra token fields are ignored; counts come through."""
        reply = gemini(serve()[0]).complete([], TOOLS)
        assert reply.usage is not None
        self.assertEqual(
            (reply.usage.prompt_tokens, reply.usage.completion_tokens), (842, 31)
        )

    def test_missing_or_partial_usage_is_fine(self) -> None:
        """No usage block, or a block with only some counts, parses."""
        for usage in (None, {}, {"total_tokens": 9}, {"prompt_tokens": 5}):
            with self.subTest(usage=usage):
                body = json.loads(json.dumps(FIXTURE))
                body.pop("usage")
                if usage is not None:
                    body["usage"] = usage
                reply = gemini(serve(body=body)[0]).complete([], TOOLS)
                self.assertEqual(len(reply.tool_calls), 2)

    def test_empty_tool_call_ids_get_stable_replacements(self) -> None:
        """Gemini may send an empty id; the loop still needs a unique one."""
        body = json.loads(json.dumps(FIXTURE))
        for call in body["choices"][0]["message"]["tool_calls"]:
            call["id"] = ""
        reply = gemini(serve(body=body)[0]).complete([], TOOLS)
        ids = [call.id for call in reply.tool_calls]
        self.assertTrue(all(ids))
        self.assertEqual(len(set(ids)), 2)

    def test_oversized_extra_content_is_malformed(self) -> None:
        """An absurd signature is refused instead of replayed forever."""
        body = json.loads(json.dumps(FIXTURE))
        call = body["choices"][0]["message"]["tool_calls"][0]
        call["extra_content"]["google"]["thought_signature"] = "x" * 200_000
        with self.assertRaises(ModelError) as caught:
            gemini(serve(body=body)[0]).complete([], TOOLS)
        self.assertEqual(caught.exception.kind, ModelErrorKind.MALFORMED)

    def test_text_reply_without_tools(self) -> None:
        """A plain answer parses with no tool calls."""
        body = {"choices": [{"message": {"role": "assistant", "content": "Done."}}]}
        reply = gemini(serve(body=body)[0]).complete([], [])
        self.assertEqual((reply.content, reply.tool_calls), ("Done.", ()))


class ErrorMappingTests(unittest.TestCase):
    """Gemini's HTTP errors map onto the existing error kinds."""

    def failure(
        self,
        status: int,
        body: object,
        headers: Mapping[str, str] | None = None,
    ) -> ModelError:
        """Return the error raised for a failed reply."""
        transport, _ = serve(status, body, headers)
        with self.assertRaises(ModelError) as caught:
            gemini(transport).complete([], TOOLS)
        return caught.exception

    def test_429_is_rate_limited_with_retry_after(self) -> None:
        """The Retry-After header becomes the wait."""
        error = self.failure(
            429,
            [{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "q"}}],
            {"Retry-After": "7"},
        )
        self.assertEqual(error.kind, ModelErrorKind.RATE_LIMITED)
        self.assertEqual(error.retry_after, 7.0)
        self.assertTrue(error.retryable)

    def test_429_retry_delay_in_the_body(self) -> None:
        """Without a header, Google's RetryInfo ``retryDelay`` is used."""
        body = [
            {
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "message": "quota",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.RetryInfo",
                            "retryDelay": "34s",
                        }
                    ],
                }
            }
        ]
        error = self.failure(429, body)
        self.assertEqual(error.kind, ModelErrorKind.RATE_LIMITED)
        self.assertEqual(error.retry_after, 34.0)

    def test_429_with_unreadable_body_has_no_wait(self) -> None:
        """A body that is not Google's error shape leaves ``retry_after`` unset."""
        for body in ("nope", [], {"error": "x"}, [{"error": {"details": "x"}}]):
            with self.subTest(body=body):
                error = self.failure(429, body)
                self.assertEqual(error.kind, ModelErrorKind.RATE_LIMITED)
                self.assertIsNone(error.retry_after)

    def test_503_is_unavailable(self) -> None:
        """An overloaded model is retryable."""
        error = self.failure(
            503, [{"error": {"code": 503, "status": "UNAVAILABLE", "message": "busy"}}]
        )
        self.assertEqual(error.kind, ModelErrorKind.UNAVAILABLE)
        self.assertTrue(error.retryable)

    def test_400_is_rejected_and_not_retryable(self) -> None:
        """A missing thought signature is a 400 that retrying cannot fix."""
        error = self.failure(
            400,
            [
                {
                    "error": {
                        "code": 400,
                        "status": "INVALID_ARGUMENT",
                        "message": "Function call is missing a thought_signature",
                    }
                }
            ],
        )
        self.assertEqual(error.kind, ModelErrorKind.REJECTED)
        self.assertFalse(error.retryable)
        self.assertNotIn("thought_signature", error.detail)

    def test_404_retired_model_is_rejected(self) -> None:
        """A model that is no longer available to new users is rejected."""
        error = self.failure(404, [{"error": {"code": 404, "message": "no longer"}}])
        self.assertEqual(error.kind, ModelErrorKind.REJECTED)

    def test_errors_never_contain_the_key(self) -> None:
        """Student-facing details name neither the key nor the response body."""
        error = self.failure(400, {"error": {"message": "bad key gem-key"}})
        self.assertNotIn("gem-key", error.detail)


class EnvironmentTests(unittest.TestCase):
    """``model_from_env`` with ``DEADLINE_AGENT_PROVIDER=gemini``."""

    ENV: ClassVar[dict[str, str]] = {
        "DEADLINE_AGENT_PROVIDER": "gemini",
        "GEMINI_API_KEY": "gem-key",
    }

    def test_gemini_defaults_the_model(self) -> None:
        """The key is enough; the model defaults to ``gemini-3-flash-preview``."""
        model = model_from_env(self.ENV)
        assert model is not None
        self.assertEqual(model.name, "gemini-3-flash-preview")
        self.assertIs(model.provider, GEMINI)

    def test_model_comes_from_the_env_var(self) -> None:
        """``DEADLINE_AGENT_MODEL`` overrides the default."""
        model = model_from_env(
            self.ENV | {"DEADLINE_AGENT_MODEL": "gemini-3.5-flash-lite"}
        )
        assert model is not None
        self.assertEqual(model.name, "gemini-3.5-flash-lite")

    def test_gemini_needs_its_own_key(self) -> None:
        """An OpenRouter key does not configure Gemini."""
        self.assertIsNone(
            model_from_env(
                {"DEADLINE_AGENT_PROVIDER": "gemini", "OPENROUTER_API_KEY": "k"}
            )
        )

    def test_openrouter_is_unchanged(self) -> None:
        """Without a provider the OpenRouter rules still apply."""
        self.assertIsNone(model_from_env({"OPENROUTER_API_KEY": "k"}))
        model = model_from_env(
            {"OPENROUTER_API_KEY": "k", "DEADLINE_AGENT_MODEL": "vendor/m"}
        )
        assert model is not None
        self.assertEqual(model.provider.name, "openrouter")

    def test_unknown_provider_leaves_the_agent_unconfigured(self) -> None:
        """A bad provider name is not a URL and not a fallback."""
        env = {"DEADLINE_AGENT_PROVIDER": "https://evil.example", "GEMINI_API_KEY": "k"}
        self.assertIsNone(model_from_env(env))

    def test_no_url_is_read_from_the_environment(self) -> None:
        """Base-URL style variables are ignored (SSRF guard)."""
        env = self.ENV | {
            "DEADLINE_AGENT_URL": "http://169.254.169.254/",
            "GEMINI_BASE_URL": "http://localhost:9/",
            "OPENAI_BASE_URL": "http://localhost:9/",
        }
        model = model_from_env(env)
        assert model is not None
        self.assertEqual(model.provider.url, GEMINI_URL)

    def test_explicit_provider_and_key_variable(self) -> None:
        """The CLIs pick a provider and a numbered key without touching env."""
        env = {"GEMINI_API_KEY_3": "three", "GEMINI_API_KEY": "default"}
        model = model_from_env(env, provider="gemini", api_key_env="GEMINI_API_KEY_3")
        assert model is not None
        self.assertEqual(model._api_key, "three")
        self.assertIsNone(
            model_from_env(env, provider="gemini", api_key_env="GEMINI_API_KEY_9")
        )


if __name__ == "__main__":
    unittest.main()
