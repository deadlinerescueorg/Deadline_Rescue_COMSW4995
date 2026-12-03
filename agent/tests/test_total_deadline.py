"""A model request has a true total deadline, not only per-phase timeouts.

httpx limits connect, read and write separately, and a provider that keeps
sending bytes while the model thinks resets the read timer indefinitely. These
tests trickle a response body through a mock transport on a fake clock and
check that the total deadline fires anyway, for the agent's model client and
for the scheduling baseline that shares its request helper.
"""

import gzip
import json
import threading
import unittest
from collections.abc import Iterator
from time import monotonic as real_monotonic
from unittest.mock import patch

import httpx2

from agent.llm import (
    ChatCompletionsModel,
    ModelError,
    ModelErrorKind,
    RequestLimits,
    post_within_deadline,
)
from agent.providers import OPENROUTER_URL
from evaluation.scheduling.cases import evaluation_cases
from evaluation.scheduling.run import (
    BASELINE_TOTAL_TIMEOUT_SECONDS,
    Channel,
    openrouter_attempt,
)

LIMITS = RequestLimits(phase_seconds=30.0, total_seconds=25.0)
BODY = json.dumps(
    {
        "choices": [{"message": {"content": "hello"}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
    }
).encode()


class FakeClock:
    """A monotonic clock that only moves when a test advances it."""

    def __init__(self) -> None:
        """Start at an arbitrary nonzero time."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Return the current fake time."""
        return self.now


class TrickleStream(httpx2.SyncByteStream):
    """A body sent in small chunks, each arriving ``gap`` seconds after the last.

    Every gap is well inside any read timeout, so only a total deadline can
    stop the transfer. ``closed`` records whether the client released it.
    """

    def __init__(self, clock: FakeClock, chunks: list[bytes], gap: float) -> None:
        """Remember the clock to advance and the chunks to send."""
        self.clock = clock
        self.chunks = chunks
        self.gap = gap
        self.closed = False
        self.sent = 0

    def __iter__(self) -> Iterator[bytes]:
        """Yield each chunk after advancing the fake clock by ``gap``."""
        for chunk in self.chunks:
            self.clock.now += self.gap
            self.sent += 1
            yield chunk

    def close(self) -> None:
        """Record that the client released the stream."""
        self.closed = True


def trickle(
    clock: FakeClock, body: bytes, *, gap: float, pieces: int = 10
) -> tuple[httpx2.MockTransport, TrickleStream]:
    """Return a transport whose 200 reply streams ``body`` in ``pieces`` chunks."""
    size = -(-len(body) // pieces)
    chunks = [body[start : start + size] for start in range(0, len(body), size)]
    stream = TrickleStream(clock, chunks, gap)
    transport = httpx2.MockTransport(
        lambda _request: httpx2.Response(200, stream=stream)
    )
    return transport, stream


class PostWithinDeadlineTests(unittest.TestCase):
    """The shared helper that enforces one deadline over the whole exchange."""

    def setUp(self) -> None:
        """Install a fake monotonic clock for the helper."""
        self.clock = FakeClock()
        patcher = patch("agent.llm.monotonic", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_slow_trickle_hits_the_total_deadline(self) -> None:
        """Bytes that keep arriving cannot stretch a request past its deadline."""
        transport, stream = trickle(self.clock, BODY, gap=10.0)
        with self.assertRaises(httpx2.TimeoutException):
            post_within_deadline(
                OPENROUTER_URL,
                headers={},
                json={},
                limits=LIMITS,
                transport=transport,
            )
        self.assertTrue(stream.closed)
        # The third 10 s chunk crosses 25 s, so the rest is never read.
        self.assertEqual(stream.sent, 3)

    def test_normal_reply_is_returned_whole(self) -> None:
        """A reply that arrives in time is returned with status, headers, body."""
        transport, _ = trickle(self.clock, BODY, gap=0.1)
        response = post_within_deadline(
            OPENROUTER_URL,
            headers={},
            json={},
            limits=LIMITS,
            transport=transport,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, BODY)

    def test_error_status_keeps_its_headers(self) -> None:
        """A 429 is returned so the caller can read ``Retry-After`` from it."""
        transport = httpx2.MockTransport(
            lambda _request: httpx2.Response(429, headers={"Retry-After": "7"})
        )
        response = post_within_deadline(
            OPENROUTER_URL,
            headers={},
            json={},
            limits=LIMITS,
            transport=transport,
        )
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "7")
        with self.assertRaises(httpx2.HTTPStatusError):
            response.raise_for_status()

    def test_compressed_reply_is_decoded_once(self) -> None:
        """A gzip reply is decoded by the stream and not decoded a second time."""
        transport = httpx2.MockTransport(
            lambda _request: httpx2.Response(
                200, headers={"Content-Encoding": "gzip"}, content=gzip.compress(BODY)
            )
        )
        response = post_within_deadline(
            OPENROUTER_URL,
            headers={},
            json={},
            limits=LIMITS,
            transport=transport,
        )
        self.assertEqual(response.content, BODY)


class StalledStream(httpx2.SyncByteStream):
    """A body that sends one chunk and then goes silent until released."""

    def __init__(self) -> None:
        """Start unreleased."""
        self.release = threading.Event()

    def __iter__(self) -> Iterator[bytes]:
        """Send one byte, then block as a stalled socket read would."""
        yield b"{"
        self.release.wait(timeout=10)


class StalledReadTests(unittest.TestCase):
    """A read that blocks past the deadline is abandoned, not waited out."""

    def test_silent_connection_returns_at_the_deadline(self) -> None:
        """The call gives up at the deadline even though the read is still blocked."""
        stream = StalledStream()
        self.addCleanup(stream.release.set)
        transport = httpx2.MockTransport(
            lambda _request: httpx2.Response(200, stream=stream)
        )
        started = real_monotonic()
        with self.assertRaises(httpx2.TimeoutException):
            post_within_deadline(
                OPENROUTER_URL,
                headers={},
                json={},
                # The phase timeout is far longer than the total deadline, as it
                # is when a model call gets its whole budget as one timeout.
                limits=RequestLimits(phase_seconds=30.0, total_seconds=0.3),
                transport=transport,
            )
        self.assertLess(real_monotonic() - started, 5.0)


class AgentDeadlineTests(unittest.TestCase):
    """``ChatCompletionsModel.complete`` maps an exhausted deadline to TIMEOUT."""

    def setUp(self) -> None:
        """Install a fake monotonic clock for the helper."""
        self.clock = FakeClock()
        patcher = patch("agent.llm.monotonic", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def model(self, transport: httpx2.MockTransport) -> ChatCompletionsModel:
        """Build a 30 s model client over the mock transport."""
        return ChatCompletionsModel(
            api_key="k", model="vendor/m", timeout_seconds=30.0, transport=transport
        )

    def test_trickling_reply_times_out(self) -> None:
        """A reply still trickling after the configured timeout is a timeout."""
        transport, stream = trickle(self.clock, BODY, gap=10.0)
        with self.assertRaises(ModelError) as caught:
            self.model(transport).complete([{"role": "user", "content": "hi"}], [])
        self.assertIs(caught.exception.kind, ModelErrorKind.TIMEOUT)
        self.assertTrue(stream.closed)

    def test_prompt_reply_is_parsed_with_usage(self) -> None:
        """A reply that arrives in time still yields text and usage."""
        transport, _ = trickle(self.clock, BODY, gap=1.0)
        reply = self.model(transport).complete([{"role": "user", "content": "hi"}], [])
        self.assertEqual(reply.content, "hello")
        assert reply.usage is not None
        self.assertEqual(reply.usage.prompt_tokens, 3)


class BaselineDeadlineTests(unittest.TestCase):
    """The scheduling baseline records ``provider_timeout`` at its deadline."""

    def setUp(self) -> None:
        """Install a fake monotonic clock for the helper."""
        self.clock = FakeClock()
        patcher = patch("agent.llm.monotonic", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.case = evaluation_cases()[0]

    def test_total_deadline_is_generous_and_documented(self) -> None:
        """The baseline waits well past the old 30 s phase timeout."""
        self.assertGreaterEqual(BASELINE_TOTAL_TIMEOUT_SECONDS, 120)

    def test_trickling_reply_is_a_provider_timeout(self) -> None:
        """A reply slower than the total deadline is unresolved, not endless."""
        gap = BASELINE_TOTAL_TIMEOUT_SECONDS / 4
        transport, stream = trickle(self.clock, BODY, gap=gap)
        attempt = openrouter_attempt(
            self.case, model="example/fake", api_key="k", channel=Channel(transport)
        )
        self.assertEqual(attempt.status, "unresolved")
        self.assertEqual(attempt.failure, "provider_timeout")
        self.assertEqual(attempt.model_calls, 1)
        self.assertTrue(stream.closed)

    def test_slow_but_inside_the_deadline_is_parsed(self) -> None:
        """A 60 s reply, slower than the old 30 s setting, now succeeds."""
        output = json.dumps({"status": "infeasible", "sessions": []})
        body = json.dumps(
            {
                "choices": [{"message": {"content": output}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1, "cost": 0.5},
            }
        ).encode()
        transport, _ = trickle(self.clock, body, gap=6.0)
        attempt = openrouter_attempt(
            self.case, model="example/fake", api_key="k", channel=Channel(transport)
        )
        self.assertEqual(attempt.failure, None)
        self.assertEqual(attempt.status, "infeasible")
        self.assertEqual(
            attempt.usage, {"prompt_tokens": 5, "completion_tokens": 1, "cost": 0.5}
        )


if __name__ == "__main__":
    unittest.main()
