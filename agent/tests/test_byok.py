"""Security tests for bring-your-own-key (BYOK) chat.

Every chat turn runs on the key the student sends in request headers, for that
request only. These tests drive the full app with a mock provider transport
and a sentinel key, and check that the key reaches the provider's fixed
endpoint in the ``Authorization`` header and nowhere else: not in log records
at any level, responses, the SQLite files, the action log, chat history or
exception text. They also pin down the refusals: no key, an unknown provider,
a malformed model or key, a cross-site request, and a key-test endpoint that
is rate limited. The intake parse routes, which use the same headers for
grounded extraction (``intake.assisted``), get the same checks.
"""

import io
import json
import logging
import os
import tempfile
import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx2
from fastapi.testclient import TestClient

from agent.api import (
    KEY_CHECKS_PER_MINUTE,
    app,
    provider_transport,
    turn_clock,
)
from agent.byok import (
    KEY_HEADER,
    MODEL_HEADER,
    PROVIDER_HEADER,
    KeyCheckStatus,
    UserModelError,
    redact,
    user_model_settings,
)
from agent.llm import ChatCompletionsModel, ModelError, ModelErrorKind
from agent.providers import GEMINI, GEMINI_URL, OPENROUTER, OPENROUTER_URL
from evaluation.intake.make_pdfs import render
from intake.api import app as intake_app
from intake.api import model_transport
from scheduling.api import app as scheduling_app
from scheduling.api import planning_time

SENTINEL = "SENTINEL-byok-key-must-never-leak-0123"
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
WINDOW = {"start_date": "2026-11-25", "timezone": "America/New_York"}
CSRF = {"X-Requested-With": "deadline-rescue"}
GEMINI_HEADERS = {
    PROVIDER_HEADER: "gemini",
    MODEL_HEADER: "gemini-3-flash-preview",
    KEY_HEADER: SENTINEL,
}

Handler = Callable[[httpx2.Request], httpx2.Response]


def completion(text: str) -> httpx2.Response:
    """A minimal chat-completions reply with one text message."""
    return httpx2.Response(200, json={"choices": [{"message": {"content": text}}]})


def status(code: int, body: object = None) -> Handler:
    """A handler that always answers ``code`` with a JSON ``body``."""
    return lambda _request: httpx2.Response(code, json=body or {"error": {}})


class Provider:
    """A mock provider transport that records every outbound request."""

    def __init__(self, handler: Handler | None = None) -> None:
        """Answer with ``handler`` (default: one short text reply)."""
        self.handler = handler or (lambda _request: completion("Here to help."))
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        """Record the request and answer it."""
        self.requests.append(request)
        return self.handler(request)


class ByokHarness(unittest.TestCase):
    """Drive the full app with isolated storage and a mock provider."""

    def setUp(self) -> None:
        """Isolate the databases, freeze the clocks and capture every log line."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = patch.dict(
            os.environ,
            DEADLINE_DB=str(self.folder / "workspace.sqlite3"),
            DEADLINE_PLAN_DB=str(self.folder / "plans.sqlite3"),
            DEADLINE_AGENT_DB=str(self.folder / "agent.sqlite3"),
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.provider = Provider()
        self.clock = NOW
        for target in (app, scheduling_app):
            overrides = patch.dict(
                target.dependency_overrides,
                {
                    planning_time: lambda: NOW,
                    turn_clock: lambda: self.clock,
                    provider_transport: lambda: httpx2.MockTransport(self.provider),
                },
            )
            overrides.start()
            self.addCleanup(overrides.stop)
        sleeper = patch("agent.loop.time.sleep")
        sleeper.start()
        self.addCleanup(sleeper.stop)
        self.log = io.StringIO()
        handler = logging.StreamHandler(self.log)
        handler.setFormatter(
            logging.Formatter("%(name)s %(levelname)s %(message)s %(exc_text)s")
        )
        root = logging.getLogger()
        previous = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, handler)
        self.addCleanup(root.setLevel, previous)
        self.responses: list[httpx2.Response] = []
        self.client = TestClient(app, raise_server_exceptions=False)

    def chat(
        self, headers: dict[str, str] | None = None, message: str = "What is next?"
    ) -> httpx2.Response:
        """Send one chat turn with the CSRF header and ``headers``."""
        response = self.client.post(
            "/api/agent/chat",
            data={"message": message, **WINDOW},
            headers={**CSRF, **(GEMINI_HEADERS if headers is None else headers)},
        )
        self.responses.append(response)
        return response

    def check_key(self, headers: dict[str, str] | None = None) -> httpx2.Response:
        """Call the key-test endpoint."""
        response = self.client.post(
            "/api/agent/key/test",
            headers={**CSRF, **(GEMINI_HEADERS if headers is None else headers)},
        )
        self.responses.append(response)
        return response

    def assert_never_leaked(self) -> None:
        """The sentinel is in no log line, response, database file or history."""
        history = self.client.get("/api/agent/history")
        self.responses.append(history)
        for handler in logging.getLogger().handlers:
            handler.flush()
        self.assertNotIn(SENTINEL, self.log.getvalue())
        for response in self.responses:
            self.assertNotIn(SENTINEL, response.text)
            self.assertNotIn(SENTINEL, str(response.headers))
        for path in self.folder.iterdir():
            self.assertNotIn(SENTINEL.encode(), path.read_bytes(), path.name)


class ChatKeyTests(ByokHarness):
    """Chat turns use the student's key, for that request only."""

    def test_the_key_reaches_only_the_fixed_endpoint_in_the_auth_header(self) -> None:
        """One turn sends the key as a Bearer token to Gemini's constant URL."""
        response = self.chat()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["reply"], "Here to help.")
        (request,) = self.provider.requests
        self.assertEqual(str(request.url), GEMINI_URL)
        self.assertEqual(request.headers["Authorization"], f"Bearer {SENTINEL}")
        self.assertNotIn(SENTINEL, request.content.decode())
        self.assertEqual(json.loads(request.content)["model"], "gemini-3-flash-preview")
        self.assert_never_leaked()

    def test_openrouter_is_reached_at_its_own_constant_url(self) -> None:
        """The provider header picks an allowlisted endpoint by name."""
        headers = {
            **GEMINI_HEADERS,
            PROVIDER_HEADER: "OpenRouter",
            MODEL_HEADER: "nvidia/nemotron-3-ultra-550b-a55b:free",
        }
        self.assertEqual(self.chat(headers).status_code, 200)
        self.assertEqual(str(self.provider.requests[0].url), OPENROUTER_URL)

    def test_no_key_is_a_clear_400_without_any_upstream_call(self) -> None:
        """Without key headers nothing is called, stored or counted."""
        for headers in (
            {},
            {PROVIDER_HEADER: "gemini", MODEL_HEADER: "gemini-3-flash-preview"},
            {**GEMINI_HEADERS, KEY_HEADER: "   "},
        ):
            response = self.chat(headers)
            self.assertEqual(response.status_code, 400)
            self.assertIn(
                "your own Gemini or OpenRouter key", response.json()["detail"]
            )
        self.assertEqual(self.provider.requests, [])
        self.assertEqual(self.client.get("/api/agent/history").json()["messages"], [])

    def test_server_keys_in_the_environment_are_ignored_for_chat(self) -> None:
        """OPENROUTER_API_KEY and GEMINI_API_KEY never power a student's chat."""
        server = {
            "OPENROUTER_API_KEY": "server-openrouter-key",
            "GEMINI_API_KEY": "server-gemini-key",
            "DEADLINE_AGENT_PROVIDER": "gemini",
            "DEADLINE_AGENT_MODEL": "gemini-3-flash-preview",
        }
        with patch.dict(os.environ, server):
            self.assertEqual(self.chat({}).status_code, 400)
            self.assertEqual(self.chat().status_code, 200)
        self.assertEqual(len(self.provider.requests), 1)
        auth = self.provider.requests[0].headers["Authorization"]
        self.assertEqual(auth, f"Bearer {SENTINEL}")

    def test_only_allowlisted_providers_are_accepted(self) -> None:
        """Unknown names and URLs are refused before any call, without echo."""
        for name in ("openai", "https://evil.example", "gemini@evil", "", "anthropic"):
            response = self.chat({**GEMINI_HEADERS, PROVIDER_HEADER: name})
            self.assertEqual(response.status_code, 422, name)
            self.assertIn("Gemini or OpenRouter", response.json()["detail"])
            if name:
                self.assertNotIn(name, response.text)
        self.assertEqual(self.provider.requests, [])

    def test_malformed_models_and_keys_are_refused_without_echo(self) -> None:
        """Conservative patterns guard the model ID and the key."""
        bad_models = (
            "../../admin",
            "model with spaces",
            "x" * 101,
            "-starts-with-dash",
            SENTINEL,
            "sk-or-v1-0123456789",
            "AIzaSyExampleExample",
            "vendor/sk-or-v1-0123456789",
            "m" + SENTINEL[:20],
            "vendor/" + SENTINEL[5:25] + ":free",
        )
        for model in bad_models:
            response = self.chat({**GEMINI_HEADERS, MODEL_HEADER: model})
            self.assertEqual(response.status_code, 422, model)
            self.assertNotIn(model, response.text)
        for key in ("short", "k" * 600 + SENTINEL, "has space " + SENTINEL):
            response = self.chat({**GEMINI_HEADERS, KEY_HEADER: key})
            self.assertEqual(response.status_code, 422)
            self.assertNotIn(SENTINEL, response.text)
        self.assertEqual(self.provider.requests, [])
        self.assert_never_leaked()

    def test_a_missing_model_uses_the_provider_default_or_is_refused(self) -> None:
        """Gemini has a default model; OpenRouter needs one named."""
        self.assertEqual(
            self.chat({**GEMINI_HEADERS, MODEL_HEADER: ""}).status_code, 200
        )
        headers = {PROVIDER_HEADER: "openrouter", KEY_HEADER: SENTINEL}
        self.assertEqual(self.chat(headers).status_code, 422)
        self.assertEqual(len(self.provider.requests), 1)

    def test_cross_site_requests_are_refused_before_any_call(self) -> None:
        """CSRF protection still applies to chat and the key test."""
        for path in ("/api/agent/chat", "/api/agent/key/test"):
            response = self.client.post(
                path,
                data={"message": "hi", **WINDOW},
                headers={**GEMINI_HEADERS, "Sec-Fetch-Site": "cross-site"},
            )
            self.assertEqual(response.status_code, 403, path)
        self.assertEqual(self.provider.requests, [])

    def test_a_rejected_key_is_named_in_plain_language(self) -> None:
        """401, and a 400 or 403 that names the API key, mean a bad key."""
        invalid = [{"error": {"code": 400, "message": f"API key {SENTINEL} invalid"}}]
        not_for_api = {"error": {"message": "API key not valid for this API."}}
        for handler in (status(401), status(403, not_for_api), status(400, invalid)):
            self.provider.handler = handler
            self.provider.requests.clear()
            result = self.chat().json()
            self.assertEqual(result["outcome"], "blocker")
            self.assertEqual(result["blocked_step"], "model:key_rejected")
            self.assertIn("Your Gemini key was rejected", result["reply"])
            self.assertIn("Settings", result["reply"])
            self.assertEqual(len(self.provider.requests), 1, "no retry on a bad key")
        self.assert_never_leaked()

    def test_a_rate_limited_key_is_named_in_plain_language(self) -> None:
        """A provider 429 says the student's own key hit its limit."""
        self.provider.handler = status(429)
        result = self.chat().json()
        self.assertEqual(result["blocked_step"], "model:rate_limited")
        self.assertIn("Your Gemini key hit its rate limit", result["reply"])
        self.assert_never_leaked()

    def test_other_403s_are_not_blamed_on_the_key(self) -> None:
        """A moderation flag or a disabled API is a refusal, not a bad key."""
        flagged = {"error": {"message": "Input was flagged by moderation."}}
        self.provider.handler = status(403, flagged)
        result = self.chat().json()
        self.assertEqual(result["blocked_step"], "model:rejected")
        self.assertNotIn("key", result["reply"].split(".")[0])

    def test_a_key_pasted_into_the_chat_is_redacted_before_storage(self) -> None:
        """The model and the stored history see ``[redacted]``, not the key."""
        self.chat(message=f"my key is {SENTINEL}")
        sent = json.loads(self.provider.requests[0].content)["messages"]
        self.assertNotIn(SENTINEL, json.dumps(sent))
        history = self.client.get("/api/agent/history").json()["messages"]
        self.assertIn("my key is [redacted]", [m["content"] for m in history])
        self.assert_never_leaked()

    def test_upstream_errors_that_echo_the_key_are_redacted(self) -> None:
        """Transport errors and error bodies containing the key never surface."""

        def explode(_request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError(f"cannot connect with {SENTINEL}")

        for handler in (
            explode,
            status(500, {"error": {"message": f"bad key {SENTINEL}"}}),
            status(422, {"error": {"message": f"bad key {SENTINEL}"}}),
        ):
            self.provider.handler = handler
            self.assertEqual(self.chat().status_code, 200)
        self.provider.handler = lambda _request: completion(f"echo {SENTINEL}")
        self.chat()
        self.assert_never_leaked()

    def test_workspace_turn_limits_still_apply(self) -> None:
        """A key does not lift the per-workspace turn limit."""
        codes = [self.chat().status_code for _ in range(7)]
        self.assertEqual(codes[-1], 429)
        self.assertEqual(len(self.provider.requests), 6)


class KeyTestEndpointTests(ByokHarness):
    """``POST /api/agent/key/test`` makes one cheap, authenticated call."""

    def test_a_working_key_reports_ok(self) -> None:
        """Gemini's key check lists models with the key as a Bearer token."""
        self.provider.handler = status(200, {"data": []})
        body = self.check_key().json()
        self.assertEqual(body["status"], "ok")
        self.assertIn("Gemini", body["message"])
        (request,) = self.provider.requests
        self.assertEqual(request.method, "GET")
        self.assertEqual(str(request.url), GEMINI.check_url)
        self.assertEqual(request.headers["Authorization"], f"Bearer {SENTINEL}")
        self.assert_never_leaked()

    def test_openrouter_checks_the_key_endpoint(self) -> None:
        """OpenRouter's model list is public, so its key endpoint is used."""
        self.provider.handler = status(200, {"data": {}})
        headers = {**GEMINI_HEADERS, PROVIDER_HEADER: "openrouter"}
        self.assertEqual(self.check_key(headers).json()["status"], "ok")
        self.assertEqual(str(self.provider.requests[0].url), OPENROUTER.check_url)

    def test_rejected_and_rate_limited_keys(self) -> None:
        """Each failure maps to a status and a plain-language message."""
        cases = (
            (status(401), KeyCheckStatus.REJECTED, "rejected"),
            (
                status(400, {"error": {"message": "API key not valid."}}),
                KeyCheckStatus.REJECTED,
                "rejected",
            ),
            (status(429), KeyCheckStatus.RATE_LIMITED, "rate limit"),
            (status(503), KeyCheckStatus.UNAVAILABLE, "try again"),
        )
        for handler, expected, phrase in cases:
            self.provider.handler = handler
            body = self.check_key().json()
            self.assertEqual(body["status"], expected.value)
            self.assertIn(phrase, body["message"])
        self.assert_never_leaked()

    def test_missing_or_bad_headers_make_no_call(self) -> None:
        """The key test validates exactly like chat."""
        self.assertEqual(self.check_key({}).status_code, 400)
        bad = {**GEMINI_HEADERS, PROVIDER_HEADER: "https://169.254.169.254"}
        self.assertEqual(self.check_key(bad).status_code, 422)
        self.assertEqual(self.provider.requests, [])

    def test_the_key_test_is_rate_limited_per_workspace(self) -> None:
        """Past the per-minute allowance the endpoint answers 429, uncalled."""
        self.provider.handler = status(200, {"data": []})
        for _ in range(KEY_CHECKS_PER_MINUTE):
            self.assertEqual(self.check_key().status_code, 200)
        refused = self.check_key()
        self.assertEqual(refused.status_code, 429)
        self.assertIn("Retry-After", refused.headers)
        self.assertEqual(len(self.provider.requests), KEY_CHECKS_PER_MINUTE)
        self.clock = NOW + timedelta(minutes=2)
        self.assertEqual(self.check_key().status_code, 200)
        # Key checks do not use up chat turns.
        self.assertEqual(self.chat().status_code, 200)

    def test_the_key_test_has_a_server_wide_cap(self) -> None:
        """Dropping the cookie for a fresh allowance still hits the shared cap."""
        self.provider.handler = status(200, {"data": []})
        shared = ((timedelta(minutes=1), 3),)
        with patch("agent.api.SHARED_KEY_CHECK_LIMITS", shared):
            for _ in range(3):
                # A new client per call: no cookie, so a new workspace each time.
                fresh = TestClient(app)
                self.addCleanup(fresh.close)
                ok = fresh.post(
                    "/api/agent/key/test", headers={**CSRF, **GEMINI_HEADERS}
                )
                self.assertEqual(ok.status_code, 200)
            refused = TestClient(app).post(
                "/api/agent/key/test", headers={**CSRF, **GEMINI_HEADERS}
            )
        self.assertEqual(refused.status_code, 429)
        self.assertIn("busy", refused.json()["detail"])
        self.assertEqual(len(self.provider.requests), 3)


class ExtensionKeyTests(ByokHarness):
    """The extension-email endpoint holds the key to the same standard as chat."""

    def setUp(self) -> None:
        """Save two assignments of which only one fits before 10:30."""
        super().setUp()
        tasks = [
            {
                "id": task_id,
                "title": title,
                "course": "CHEM 101",
                "due": "2026-11-25T10:30:00",
                "minutes": 90,
                "priority": priority,
                "source": "assignment.pdf",
                "page": 1,
                "excerpt": "Private source passage",
            }
            for task_id, title, priority in (
                ("fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01", "Essay", "high"),
                ("43c1c4f4-5bd4-44a0-abfa-795e77d78002", "Quiz", "low"),
            )
        ]
        self.client.post(
            "/api/intake/confirm", json={"timezone": "America/New_York", "tasks": tasks}
        ).raise_for_status()

    def draft(self, headers: dict[str, str] | None = None) -> httpx2.Response:
        """Ask for an extension email about the Quiz."""
        response = self.client.post(
            "/api/agent/extension-draft",
            json={"task_id": "43c1c4f4-5bd4-44a0-abfa-795e77d78002", **WINDOW},
            headers={**CSRF, **(GEMINI_HEADERS if headers is None else headers)},
        )
        self.responses.append(response)
        return response

    def test_the_key_reaches_only_the_fixed_endpoint_in_the_auth_header(self) -> None:
        """The sentinel is a Bearer token to Gemini's URL, never in the body."""
        response = self.draft()
        self.assertEqual(response.status_code, 200, response.text)
        (request,) = self.provider.requests
        self.assertEqual(str(request.url), GEMINI_URL)
        self.assertEqual(request.headers["Authorization"], f"Bearer {SENTINEL}")
        self.assertNotIn(SENTINEL, request.content.decode())
        self.assert_never_leaked()

    def test_a_model_that_echoes_the_key_is_redacted_and_rejected(self) -> None:
        """Echoed key text never reaches the email; the template is returned."""
        self.provider.handler = lambda _request: completion(f"My key is {SENTINEL}.")
        response = self.draft()
        self.assertEqual(response.json()["source"], "template")
        self.assert_never_leaked()

    def test_upstream_errors_that_echo_the_key_never_leak(self) -> None:
        """A failing provider yields the template and no key text anywhere."""
        self.provider.handler = status(500, {"error": {"message": f"bad {SENTINEL}"}})
        response = self.draft()
        self.assertEqual(response.json()["source"], "template")
        self.assert_never_leaked()

    def test_invalid_headers_are_refused_without_echo_or_call(self) -> None:
        """A bad provider, model or key is a 422 that never repeats the value."""
        for headers in (
            {**GEMINI_HEADERS, PROVIDER_HEADER: SENTINEL},
            {**GEMINI_HEADERS, MODEL_HEADER: SENTINEL},
            {**GEMINI_HEADERS, KEY_HEADER: SENTINEL + " x"},
        ):
            self.assertEqual(self.draft(headers).status_code, 422)
        self.assertEqual(self.provider.requests, [])
        self.assert_never_leaked()

    def test_no_key_gives_the_template_without_any_upstream_call(self) -> None:
        """The same endpoint stays useful, and silent, without a key."""
        response = self.draft({})
        self.assertEqual(response.json()["source"], "template")
        self.assertEqual(self.provider.requests, [])

    def test_cross_site_requests_are_refused_before_any_call(self) -> None:
        """A cross-site post gets 403 and the key is never sent on."""
        response = self.client.post(
            "/api/agent/extension-draft",
            json={"task_id": "x", **WINDOW},
            headers={**GEMINI_HEADERS, "Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.provider.requests, [])


SYLLABUS = "CS 101\nHomework 1 due Friday, Feb 6, 2026 at 11:59 PM.\n"
EXTRACTED = json.dumps(
    {
        "items": [
            {
                "title": "Homework 1",
                "course": "CS 101",
                "due_text": "Friday, Feb 6, 2026 at 11:59 PM",
                "source_quote": "Homework 1 due Friday, Feb 6, 2026 at 11:59 PM.",
            }
        ]
    }
)


class ParseKeyTests(ByokHarness):
    """Grounded extraction on the parse routes keeps every key guarantee."""

    def setUp(self) -> None:
        """Route the intake app's model calls to the same mock provider."""
        super().setUp()
        overrides = patch.dict(
            intake_app.dependency_overrides,
            {model_transport: lambda: httpx2.MockTransport(self.provider)},
        )
        overrides.start()
        self.addCleanup(overrides.stop)
        self.provider.handler = lambda _request: completion(EXTRACTED)

    def parse_text(self, headers: dict[str, str] | None = None) -> httpx2.Response:
        """Post the syllabus to ``/parse/text`` through the full app."""
        response = self.client.post(
            "/api/intake/parse/text",
            json={"text": SYLLABUS, "timezone": "America/New_York"},
            headers={**CSRF, **(GEMINI_HEADERS if headers is None else headers)},
        )
        self.responses.append(response)
        return response

    def parse_pdf(self) -> httpx2.Response:
        """Post the syllabus as a PDF to ``/parse/pdf`` through the full app."""
        response = self.client.post(
            "/api/intake/parse/pdf",
            files={"file": ("syllabus.pdf", render(SYLLABUS))},
            data={"timezone": "America/New_York"},
            headers={**CSRF, **GEMINI_HEADERS},
        )
        self.responses.append(response)
        return response

    def test_the_key_reaches_only_the_fixed_endpoint_from_both_routes(self) -> None:
        """Each parse sends the key once, as a Bearer token, to Gemini's URL."""
        for response in (self.parse_text(), self.parse_pdf()):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["X-Intake-Reader"], "assistant")
            self.assertEqual(response.json()[0]["due"], "2026-02-06T23:59")
        self.assertEqual(len(self.provider.requests), 2)
        for request in self.provider.requests:
            self.assertEqual(str(request.url), GEMINI_URL)
            self.assertEqual(request.headers["Authorization"], f"Bearer {SENTINEL}")
            self.assertNotIn(SENTINEL, request.content.decode())
        self.assert_never_leaked()

    def test_server_keys_in_the_environment_are_never_used(self) -> None:
        """Without the student's key, parsing makes no model call at all."""
        server = {
            "OPENROUTER_API_KEY": "server-openrouter-key",
            "GEMINI_API_KEY": "server-gemini-key",
            "DEADLINE_AGENT_PROVIDER": "gemini",
            "DEADLINE_AGENT_MODEL": "gemini-3-flash-preview",
        }
        with patch.dict(os.environ, server):
            response = self.parse_text({})
        self.assertEqual(response.headers["X-Intake-Reader"], "built-in")
        self.assertEqual(self.provider.requests, [])

    def test_malformed_headers_are_not_echoed_or_sent(self) -> None:
        """A key pasted as the model name falls back without any call."""
        response = self.parse_text({**GEMINI_HEADERS, MODEL_HEADER: SENTINEL})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-Intake-Fallback"], "settings")
        self.assertEqual(self.provider.requests, [])
        self.assert_never_leaked()

    def test_upstream_errors_and_replies_that_echo_the_key_never_surface(self) -> None:
        """Failures fall back to the built-in reader with nothing leaked."""

        def explode(_request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError(f"cannot connect with {SENTINEL}")

        for handler in (
            explode,
            status(401, {"error": {"message": f"bad key {SENTINEL}"}}),
            status(500, {"error": {"message": f"bad key {SENTINEL}"}}),
            lambda _request: completion(f"not json {SENTINEL}"),
        ):
            self.provider.handler = handler
            response = self.parse_text()
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["X-Intake-Reader"], "built-in")
            self.assertIn("X-Intake-Fallback", response.headers)
        echoed = EXTRACTED.replace('"Homework 1",', f'"Homework 1 {SENTINEL}",')
        self.provider.handler = lambda _request: completion(echoed)
        response = self.parse_text()
        self.assertEqual(response.json()[0]["title"], "Homework 1 [redacted]")
        self.assert_never_leaked()


class UnitTests(unittest.TestCase):
    """The parsing, redaction and repr guarantees on their own."""

    def test_redact_replaces_every_occurrence(self) -> None:
        """The key is replaced wherever it appears; an empty key changes nothing."""
        text = f"a {SENTINEL} b {SENTINEL}"
        self.assertEqual(redact(text, SENTINEL), "a [redacted] b [redacted]")
        self.assertEqual(redact("plain", ""), "plain")

    def test_settings_and_model_reprs_hide_the_key(self) -> None:
        """Neither repr nor str of the parsed settings or client shows the key."""
        settings = user_model_settings(GEMINI_HEADERS)
        assert settings is not None
        self.assertNotIn(SENTINEL, repr(settings))
        self.assertNotIn(SENTINEL, str(settings))
        model = ChatCompletionsModel(
            api_key=SENTINEL, model="gemini-3-flash-preview", provider=GEMINI
        )
        self.assertNotIn(SENTINEL, repr(model))
        self.assertNotIn(SENTINEL, str(vars(model).get("name")))

    def test_validation_errors_never_carry_the_header_values(self) -> None:
        """A refused header's value is not in the exception text."""
        for headers in (
            {**GEMINI_HEADERS, PROVIDER_HEADER: SENTINEL},
            {**GEMINI_HEADERS, MODEL_HEADER: SENTINEL},
            {**GEMINI_HEADERS, KEY_HEADER: SENTINEL + " x"},
        ):
            with self.assertRaises(UserModelError) as caught:
                user_model_settings(headers)
            self.assertNotIn(SENTINEL, str(caught.exception))
            self.assertNotIn(SENTINEL, repr(caught.exception))

    def test_model_errors_carry_no_upstream_text_or_chained_cause(self) -> None:
        """A failed call raises a fixed message with the upstream error hidden."""

        def explode(_request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError(f"cannot connect with {SENTINEL}")

        model = ChatCompletionsModel(
            api_key=SENTINEL,
            model="gemini-3-flash-preview",
            provider=GEMINI,
            transport=httpx2.MockTransport(explode),
        )
        with self.assertRaises(ModelError) as caught:
            model.complete([{"role": "user", "content": "hi"}], [])
        error = caught.exception
        self.assertEqual(error.kind, ModelErrorKind.UNAVAILABLE)
        self.assertNotIn(SENTINEL, str(error))
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__, "the request (with its key) is dropped")

    def test_tool_names_and_arguments_that_repeat_the_key_are_redacted(self) -> None:
        """A reply echoing the key in a tool call carries ``[redacted]`` instead."""
        call = {
            "id": "c1",
            "type": "function",
            "function": {"name": f"x{SENTINEL}", "arguments": f'{{"k": "{SENTINEL}"}}'},
        }
        reply = {"choices": [{"message": {"content": "", "tool_calls": [call]}}]}
        model = ChatCompletionsModel(
            api_key=SENTINEL,
            model="gemini-3-flash-preview",
            provider=GEMINI,
            transport=httpx2.MockTransport(
                lambda _request: httpx2.Response(200, json=reply)
            ),
        )
        (tool_call,) = model.complete(
            [{"role": "user", "content": "hi"}], []
        ).tool_calls
        self.assertNotIn(SENTINEL, tool_call.name + tool_call.arguments)


if __name__ == "__main__":
    unittest.main()
