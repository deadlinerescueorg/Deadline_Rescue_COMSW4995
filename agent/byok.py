"""Bring-your-own-key (BYOK): every chat turn runs on the student's own key.

The server holds no model key for chat. The browser keeps the student's
provider, model and key (in sessionStorage, or localStorage if they chose to
be remembered) and sends them with each chat or key-test request in three
headers:

* ``X-Model-Provider``: a provider *name* from the allowlist in
  :mod:`agent.providers` (``gemini`` or ``openrouter``). The endpoint comes
  from that constant entry; no URL is ever taken from the client (SSRF guard).
* ``X-Model-Name``: a model ID matching :data:`MODEL_PATTERN`. It is only
  sent inside the JSON body to the fixed endpoint.
* ``X-Model-Key``: the key, used for this request only.

The key lives in memory for one request: it is held privately by the
:class:`agent.llm.ChatCompletionsModel` built for that request, sent to the
provider in the ``Authorization`` header, and never persisted, logged,
echoed or put in an exception message. Validation errors name the header,
never its value, and headers are read by hand rather than through FastAPI's
``Header`` validation, whose 422 bodies echo the input.
"""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

import httpx2

from .llm import (
    DEFAULT_TIMEOUT_SECONDS,
    MAX_OUTPUT_TOKENS,
    ChatCompletionsModel,
    ModelErrorKind,
    RequestLimits,
    redact,
    send_within_deadline,
    status_error,
)
from .providers import PROVIDERS, Provider

__all__ = [
    "KEY_HEADER",
    "MODEL_HEADER",
    "PROVIDER_HEADER",
    "KeyCheck",
    "KeyCheckStatus",
    "MissingKeyError",
    "UserModelError",
    "UserModelSettings",
    "check_key",
    "redact",
    "user_model_settings",
]

LOG = logging.getLogger(__name__)

PROVIDER_HEADER = "X-Model-Provider"
MODEL_HEADER = "X-Model-Name"
KEY_HEADER = "X-Model-Key"

# Model IDs look like ``gemini-3-flash-preview`` or ``vendor/model:free``:
# start with a letter or digit, then letters, digits, ``. _ : / -``, at most
# 100 characters, and no ``..`` path segment.
MODEL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}")
# Prefixes of real keys (Google ``AIza``, OpenRouter and OpenAI ``sk-``) at the
# start of any model-name segment: a key pasted into the model field must not
# be sent as, or logged as, a model name.
KEY_LIKE_MODEL = re.compile(r"(?i)(?:^|[/:._-])(?:AIza|sk-)")
# A model name sharing this many consecutive characters with the key is
# refused, so no recognisable part of the key reaches the server log.
KEY_OVERLAP = 12
# A key is 16 to 512 visible ASCII characters with no spaces.
KEY_PATTERN = re.compile(r"[\x21-\x7e]{16,512}")

MISSING_KEY = (
    "Add your own Gemini or OpenRouter key in Settings → Assistant "
    "to use the assistant."
)
UNKNOWN_PROVIDER = "Choose Gemini or OpenRouter as the assistant's provider."
BAD_MODEL = (
    "That model name is not valid. Use an ID like gemini-3-flash-preview "
    "or vendor/model:free."
)
NEEDS_MODEL = "Choose a model for this provider in Settings → Assistant."
BAD_KEY = (
    "That key does not look right. Paste the whole key, without spaces, "
    "in Settings → Assistant."
)
# A key check is one small GET; it should never take long.
KEY_CHECK_SECONDS = 10.0


class UserModelError(ValueError):
    """A provider, model or key header that cannot be used (answered with 422).

    The message is one of the fixed strings above and never contains the
    rejected value.
    """


class MissingKeyError(UserModelError):
    """No key was sent (answered with 400 and no upstream call)."""


@dataclass(frozen=True)
class UserModelSettings:
    """The validated provider, model and key from one request.

    ``key`` is excluded from ``repr`` and ``str`` so it cannot reach a log.
    """

    provider: Provider
    model: str
    key: str = field(repr=False)

    def chat_model(
        self,
        transport: httpx2.BaseTransport | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_output_tokens: int = MAX_OUTPUT_TOKENS,
    ) -> ChatCompletionsModel:
        """Build the chat client for this request only."""
        model = ChatCompletionsModel(
            api_key=self.key,
            model=self.model,
            provider=self.provider,
            timeout_seconds=timeout_seconds,
            transport=transport,
        )
        model.max_output_tokens = max_output_tokens
        return model


def _header(headers: Mapping[str, str], name: str) -> str:
    """Return a stripped header value, or an empty string."""
    return (headers.get(name) or "").strip()


def user_model_settings(headers: Mapping[str, str]) -> UserModelSettings:
    """Validate the three BYOK headers.

    Raises:
        MissingKeyError: no key was sent.
        UserModelError: an unknown provider, or a malformed model or key.
    """
    key = _header(headers, KEY_HEADER)
    if not key:
        raise MissingKeyError(MISSING_KEY)
    provider = PROVIDERS.get(_header(headers, PROVIDER_HEADER).lower())
    if provider is None:
        raise UserModelError(UNKNOWN_PROVIDER)
    if not KEY_PATTERN.fullmatch(key):
        raise UserModelError(BAD_KEY)
    model = _header(headers, MODEL_HEADER) or provider.default_model or ""
    if not model:
        raise UserModelError(NEEDS_MODEL)
    if (
        not MODEL_PATTERN.fullmatch(model)
        or ".." in model
        or KEY_LIKE_MODEL.search(model)
        or _shares_part_of(model, key)
    ):
        raise UserModelError(BAD_MODEL)
    return UserModelSettings(provider, model, key)


def _shares_part_of(model: str, key: str) -> bool:
    """Report whether ``model`` contains ``KEY_OVERLAP`` consecutive key characters."""
    span = min(KEY_OVERLAP, len(key))
    return any(key[i : i + span] in model for i in range(len(key) - span + 1))


class KeyCheckStatus(StrEnum):
    """The outcome of testing a key."""

    OK = "ok"
    REJECTED = "rejected"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class KeyCheck:
    """A key-test result: a status and a plain-language sentence."""

    status: KeyCheckStatus
    message: str


def check_key(
    settings: UserModelSettings, transport: httpx2.BaseTransport | None = None
) -> KeyCheck:
    """Make one cheap authenticated GET to the provider and classify the reply.

    Gemini lists models; OpenRouter reads the key's own information. Neither
    spends tokens. The reply body is never returned or logged.
    """
    provider = settings.provider
    request = httpx2.Request(
        "GET", provider.check_url, headers=provider.request_headers(settings.key)
    )
    try:
        response = send_within_deadline(
            request,
            limits=RequestLimits(KEY_CHECK_SECONDS, KEY_CHECK_SECONDS),
            transport=transport,
        )
    except httpx2.HTTPError as error:
        LOG.info("Key check failed for %s: %s", provider.name, type(error).__name__)
        return KeyCheck(
            KeyCheckStatus.UNAVAILABLE,
            f"{provider.label} could not be reached just now; try again in a minute.",
        )
    if response.is_success:
        return KeyCheck(
            KeyCheckStatus.OK, f"Your {provider.label} key works. You're all set."
        )
    failure = status_error(response, provider)
    if failure.kind is ModelErrorKind.KEY_REJECTED:
        return KeyCheck(KeyCheckStatus.REJECTED, failure.detail)
    if failure.kind is ModelErrorKind.RATE_LIMITED:
        return KeyCheck(KeyCheckStatus.RATE_LIMITED, failure.detail)
    return KeyCheck(
        KeyCheckStatus.UNAVAILABLE,
        f"{provider.label} did not confirm the key (HTTP {response.status_code}); "
        "try again in a minute.",
    )
