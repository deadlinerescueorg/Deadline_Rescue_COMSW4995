"""OpenRouter chat-completions client with tool calling.

The agent talks to any tool-capable model through OpenRouter's
OpenAI-compatible endpoint. Messages and tool schemas use that wire format:
``{"role": ..., "content": ...}`` messages and ``{"type": "function", ...}``
tools. Every transport or parsing failure becomes a :class:`ModelError` with a
kind the turn loop can use to decide whether a retry is worthwhile.
"""

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal, Protocol

import httpx2
from pydantic import BaseModel, Field, ValidationError

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_TIMEOUT_SECONDS = 30.0
SERVER_ERROR = 500
TOO_MANY_REQUESTS = 429

# A message or tool schema in the OpenAI-compatible JSON format.
Message = Mapping[str, Any]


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

    def __init__(self, kind: ModelErrorKind, detail: str) -> None:
        """Record the failure category and a student-safe description."""
        super().__init__(detail)
        self.kind = kind
        self.detail = detail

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
    """The assistant's text and any tool calls it requested."""

    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage | None = None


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


class _Message(BaseModel):
    content: str | None = None
    # Some OpenAI-compatible providers send null instead of an empty list.
    tool_calls: list[_ToolCall] | None = Field(default=None, max_length=16)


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
    ) -> None:
        """Store the credentials and model ID; no request is made yet."""
        self.name = model
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._url = url

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Send one deterministic chat-completions request with the tool list."""
        payload: dict[str, Any] = {
            "model": self.name,
            "messages": list(messages),
            "temperature": 0,
        }
        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = "auto"
        try:
            response = httpx2.post(
                self._url,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=payload,
                timeout=self._timeout,
            )
            response.raise_for_status()
            completion = _Completion.model_validate_json(response.content)
        except httpx2.TimeoutException as error:
            raise ModelError(
                ModelErrorKind.TIMEOUT, "The model did not answer in time."
            ) from error
        except httpx2.HTTPStatusError as error:
            raise _status_error(error.response.status_code) from error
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
            content=message.content or "",
            tool_calls=tuple(
                ToolCall(call.id, call.function.name, call.function.arguments)
                for call in message.tool_calls or ()
            ),
            usage=None
            if usage is None
            else Usage(usage.prompt_tokens, usage.completion_tokens),
        )


def _status_error(status: int) -> ModelError:
    """Classify an HTTP error status from the provider."""
    if status == TOO_MANY_REQUESTS:
        return ModelError(
            ModelErrorKind.RATE_LIMITED, "The model service is rate limiting requests."
        )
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
