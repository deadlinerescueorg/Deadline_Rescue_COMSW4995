"""OpenRouter chat-completions client with tool calling.

The agent talks to any tool-capable model through OpenRouter's
OpenAI-compatible endpoint. Messages and tool schemas use that wire format:
``{"role": ..., "content": ...}`` messages and ``{"type": "function", ...}``
tools. Every transport or parsing failure becomes a :class:`ModelError` with a
kind the turn loop can use to decide whether a retry is worthwhile.
"""

import math
import os
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from threading import Event
from time import monotonic
from typing import Any, Literal, Protocol

import httpx2
from pydantic import BaseModel, Field, ValidationError

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_TIMEOUT_SECONDS = 30.0
# Upper bound on generated tokens per reply; tool calls and short replies fit.
MAX_OUTPUT_TOKENS = 2048
SERVER_ERROR = 500
TOO_MANY_REQUESTS = 429
REQUEST_TIMEOUT = 408
# Assistant-message fields some providers require echoed back unchanged.
REASONING_FIELDS = ("reasoning", "reasoning_details")

# A message or tool schema in the OpenAI-compatible JSON format.
Message = Mapping[str, Any]


@dataclass(frozen=True)
class RequestLimits:
    """How long one request may take.

    ``phase_seconds`` is the httpx timeout applied to connect, read and write
    separately; ``total_seconds`` is the true deadline for the whole exchange.
    """

    phase_seconds: float
    total_seconds: float


def post_within_deadline(
    url: str,
    *,
    headers: Mapping[str, str],
    json: Mapping[str, object],
    limits: RequestLimits,
    transport: httpx2.BaseTransport | None = None,
) -> httpx2.Response:
    """POST JSON and return the whole reply, enforcing a true total deadline.

    An httpx ``timeout`` limits connect, read and write separately, so a
    provider that keeps a connection alive by sending bytes while the model
    thinks resets the read timer forever and the request is unbounded. The
    exchange runs in a worker thread that streams the body and checks a
    monotonic deadline after every chunk, while the caller waits at most
    ``limits.total_seconds``. Past that, the caller gets
    :class:`httpx2.ReadTimeout`, which callers already treat as a timeout, even
    if the worker is blocked in a silent read; the worker then closes its
    stream the next time it wakes (at the latest when the phase timeout expires)
    and exits. The phase timeout, capped at the total, still applies so a
    connection that goes silent fails sooner.

    The reply's status and headers (for example ``Retry-After``) are returned
    on an ordinary :class:`httpx2.Response` whose body is already decoded.
    ``transport`` exists so tests can supply a mock transport.
    """
    abandoned = Event()
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="model-request")
    request = httpx2.Request("POST", url, headers=headers, json=json)
    future = pool.submit(_stream_reply, request, limits, transport, abandoned)
    try:
        return future.result(timeout=limits.total_seconds)
    except FutureTimeout:
        abandoned.set()
        raise httpx2.ReadTimeout(
            f"No complete reply within {limits.total_seconds:g} s."
        ) from None
    finally:
        # Do not wait for a worker that may still be blocked in a silent read.
        pool.shutdown(wait=False)


def _stream_reply(
    request: httpx2.Request,
    limits: RequestLimits,
    transport: httpx2.BaseTransport | None,
    abandoned: Event,
) -> httpx2.Response:
    """Stream one reply body, stopping once the deadline passes or the caller left."""
    total_seconds = limits.total_seconds
    deadline = monotonic() + total_seconds
    phase = httpx2.Timeout(min(limits.phase_seconds, total_seconds))
    with (
        httpx2.Client(timeout=phase, transport=transport) as client,
        closing(client.send(request, stream=True)) as response,
    ):
        chunks: list[bytes] = []
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            if abandoned.is_set() or monotonic() >= deadline:
                raise httpx2.ReadTimeout(
                    f"No complete reply within {total_seconds:g} s.",
                    request=response.request,
                )
        # iter_bytes already decoded any Content-Encoding and the framing is
        # gone, so those headers would be wrong on the rebuilt response.
        kept = [
            (name, value)
            for name, value in response.headers.multi_items()
            if name.lower() not in {"content-encoding", "content-length"}
        ]
        return httpx2.Response(
            response.status_code,
            headers=kept,
            content=b"".join(chunks),
            request=response.request,
        )


class ModelErrorKind(StrEnum):
    """Why a model call failed, from the agent's point of view."""

    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"
    MALFORMED = "malformed"


RETRYABLE = frozenset(
    {
        ModelErrorKind.TIMEOUT,
        ModelErrorKind.RATE_LIMITED,
        ModelErrorKind.UNAVAILABLE,
        ModelErrorKind.MALFORMED,
    }
)


class ModelError(Exception):
    """A model call that produced no usable reply."""

    def __init__(
        self, kind: ModelErrorKind, detail: str, *, retry_after: float | None = None
    ) -> None:
        """Record the failure category, a student-safe description and any wait.

        ``retry_after`` is the provider's ``Retry-After`` in seconds, if sent.
        """
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        """Report whether repeating the same call could plausibly succeed."""
        return self.kind in RETRYABLE


@dataclass(frozen=True)
class ToolCall:
    """One function call requested by the model. Arguments are raw JSON text."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Usage:
    """Token counts reported by the provider, when available."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass(frozen=True)
class ModelReply:
    """The assistant's text and any tool calls it requested.

    ``reasoning`` holds provider reasoning fields (``reasoning``,
    ``reasoning_details``) that must be echoed back on the assistant message
    so reasoning models can continue a tool-calling turn.
    """

    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage | None = None
    reasoning: Mapping[str, Any] = field(default_factory=dict)


class ChatModel(Protocol):
    """Anything that can complete a tool-enabled chat turn."""

    name: str

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Return the next assistant message or raise :class:`ModelError`."""
        ...


class _Function(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    arguments: str = Field(max_length=20_000)


class _ToolCall(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    type: Literal["function"] = "function"
    function: _Function


class _Part(BaseModel):
    type: str
    text: str | None = None


class _Message(BaseModel):
    # Some providers send content as a list of typed parts instead of a string.
    content: str | list[_Part] | None = None
    # Some OpenAI-compatible providers send null instead of an empty list.
    tool_calls: list[_ToolCall] | None = Field(default=None, max_length=16)
    reasoning: str | None = None
    reasoning_details: list[Any] | None = None

    def text(self) -> str:
        """Return the message text, joining text parts when content is a list."""
        if isinstance(self.content, list):
            return "".join(
                part.text or "" for part in self.content if part.type == "text"
            )
        return self.content or ""

    def reasoning_fields(self) -> dict[str, Any]:
        """Return the reasoning fields that were present, for echoing back."""
        return {
            name: getattr(self, name)
            for name in REASONING_FIELDS
            if getattr(self, name) is not None
        }


class _Choice(BaseModel):
    message: _Message


class _Usage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class _Completion(BaseModel):
    choices: list[_Choice] = Field(min_length=1)
    usage: _Usage | None = None


class OpenRouterModel:
    """A tool-calling model reached through OpenRouter chat completions."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        url: str = OPENROUTER_URL,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        """Store the credentials and model ID; no request is made yet."""
        self.name = model
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._url = url
        self._transport = transport

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Send one deterministic chat-completions request with the tool list."""
        payload: dict[str, Any] = {
            "model": self.name,
            "messages": list(messages),
            "temperature": 0,
            "max_tokens": MAX_OUTPUT_TOKENS,
        }
        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = "auto"
        try:
            response = post_within_deadline(
                self._url,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=payload,
                limits=RequestLimits(self._timeout, self._timeout),
                transport=self._transport,
            )
            response.raise_for_status()
            completion = _Completion.model_validate_json(response.content)
        except httpx2.TimeoutException as error:
            raise ModelError(
                ModelErrorKind.TIMEOUT, "The model did not answer in time."
            ) from error
        except httpx2.HTTPStatusError as error:
            raise _status_error(error.response) from error
        except httpx2.RequestError as error:
            raise ModelError(
                ModelErrorKind.UNAVAILABLE, "The model service could not be reached."
            ) from error
        except ValidationError as error:
            raise ModelError(
                ModelErrorKind.MALFORMED, "The model returned a malformed response."
            ) from error
        message = completion.choices[0].message
        usage = completion.usage
        return ModelReply(
            content=message.text(),
            tool_calls=tuple(
                ToolCall(call.id, call.function.name, call.function.arguments)
                for call in message.tool_calls or ()
            ),
            usage=None
            if usage is None
            else Usage(usage.prompt_tokens, usage.completion_tokens),
            reasoning=message.reasoning_fields(),
        )


def _retry_after(value: str | None) -> float | None:
    """Read a ``Retry-After`` header as seconds from now, or None if unusable.

    The header is either a number of seconds or an HTTP date; a date in the
    past means no wait.
    """
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            moment = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        return max(0.0, (moment - datetime.now(UTC)).total_seconds())
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _status_error(response: httpx2.Response) -> ModelError:
    """Classify an HTTP error response from the provider."""
    status = response.status_code
    if status == TOO_MANY_REQUESTS:
        return ModelError(
            ModelErrorKind.RATE_LIMITED,
            "The model service is rate limiting requests.",
            retry_after=_retry_after(response.headers.get("Retry-After")),
        )
    if status == REQUEST_TIMEOUT:
        return ModelError(ModelErrorKind.TIMEOUT, "The model did not answer in time.")
    if status >= SERVER_ERROR:
        return ModelError(
            ModelErrorKind.UNAVAILABLE, f"The model service failed (HTTP {status})."
        )
    return ModelError(
        ModelErrorKind.REJECTED, f"The model service rejected the request ({status})."
    )


def model_from_env(environ: Mapping[str, str] | None = None) -> OpenRouterModel | None:
    """Build the configured model, or None when the agent is not configured.

    ``OPENROUTER_API_KEY`` holds the credential and ``DEADLINE_AGENT_MODEL``
    the OpenRouter model ID (for example a ``:free`` variant).
    ``DEADLINE_AGENT_TIMEOUT`` optionally overrides the per-call timeout.
    """
    env = os.environ if environ is None else environ
    key = env.get("OPENROUTER_API_KEY", "").strip()
    model = env.get("DEADLINE_AGENT_MODEL", "").strip()
    if not key or not model:
        return None
    try:
        timeout = float(env.get("DEADLINE_AGENT_TIMEOUT", DEFAULT_TIMEOUT_SECONDS))
    except ValueError:
        timeout = DEFAULT_TIMEOUT_SECONDS
    if not 0 < timeout <= DEFAULT_TIMEOUT_SECONDS * 4:
        timeout = DEFAULT_TIMEOUT_SECONDS
    return OpenRouterModel(api_key=key, model=model, timeout_seconds=timeout)
