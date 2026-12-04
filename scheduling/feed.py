"""Building blocks for the secret calendar-subscription feed.

A student subscribes once to ``/api/scheduling/feed/<token>.ics`` and their
calendar app keeps it up to date. The URL is a bearer credential, so this
module keeps everything about handling it in one place:

* **Tokens** are 256 random bits from :func:`secrets.token_urlsafe`. The server
  stores only their SHA-256 digest (:func:`hash_token`). A token has high
  entropy, so an unsalted fast hash is the right tool: there is no password to
  guess and nothing to stretch.
* **Rate limits** (:class:`FeedRateLimiter`) bound how hard one link, all links
  together, and guessers can hit the public route. They are in-process sliding
  windows, so each server worker keeps its own count.
* **Log redaction** (:class:`RedactFeedTokens`) strips tokens from access-log
  lines. The application never logs a token itself; the web server's access
  log is the one place a path is written.
"""

import hashlib
import logging
import re
import secrets
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from math import ceil

FEED_PATH = "/api/scheduling/feed"
# 32 random bytes encode to 43 URL-safe base64 characters (256 bits).
TOKEN_BYTES = 32
_TOKEN_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")
# A feed URL inside any log text: the segment after ``/feed/`` is the secret.
_FEED_URL = re.compile(rf"({re.escape(FEED_PATH)}/)[^\s/?#\"']+")
REDACTED = "[redacted]"
# Loggers whose records carry the request path.
ACCESS_LOGGERS = ("uvicorn.access", "gunicorn.access")


def new_token() -> str:
    """Return a fresh unguessable feed token (256 bits, URL-safe)."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """Return the SHA-256 hex digest that is stored in place of ``token``."""
    return hashlib.sha256(token.encode()).hexdigest()


def is_well_formed(token: str) -> bool:
    """Whether ``token`` could have been issued, so a lookup is worth making."""
    return _TOKEN_SHAPE.fullmatch(token) is not None


class SlidingWindow:
    """Allow at most ``limit`` events in any ``window`` seconds.

    ``limit`` is a plain attribute so deployments and tests can adjust it.
    """

    def __init__(
        self,
        limit: int,
        window: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Start empty with the given budget and time source."""
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: deque[float] = deque()
        self._lock = threading.Lock()

    def hit(self) -> int | None:
        """Record one event, or return seconds to wait when the budget is spent.

        A refused event is not recorded, so waiting out the answer is enough.
        """
        with self._lock:
            return _take(self._hits, self.limit, self.window, self._clock())


class KeyedWindows:
    """A sliding window per key, remembering at most ``max_keys`` keys.

    The least recently used key is forgotten first, so random keys cannot make
    memory grow. A forgotten key simply starts with a fresh budget; the shared
    global windows still cap the total.
    """

    def __init__(
        self,
        limit: int,
        window: float = 60.0,
        max_keys: int = 4096,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Start with no tracked keys."""
        self.limit = limit
        self.window = window
        self.max_keys = max_keys
        self._clock = clock
        self.tracked: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, key: str) -> int | None:
        """Record one event for ``key``; see :meth:`SlidingWindow.hit`."""
        with self._lock:
            hits = self.tracked.setdefault(key, deque())
            self.tracked.move_to_end(key)
            while len(self.tracked) > self.max_keys:
                self.tracked.popitem(last=False)
            return _take(hits, self.limit, self.window, self._clock())


def _take(hits: deque[float], limit: int, window: float, now: float) -> int | None:
    """Drop expired timestamps, then record ``now`` unless the budget is spent."""
    while hits and hits[0] <= now - window:
        hits.popleft()
    if len(hits) >= limit:
        return max(1, ceil(hits[0] + window - now)) if hits else 1
    hits.append(now)
    return None


class FeedRateLimiter:
    """The three ceilings on the public feed route.

    * ``per_token``: one link may be fetched ``30`` times a minute. Calendar
      apps poll hourly at most, so this only stops a runaway client. It is
      charged only once the token matched a real feed, so junk tokens cannot
      push a real token's window out of the bounded table.
    * ``unknown``: ``60`` requests a minute across all links may name a token
      that does not exist. This bounds guessing and keeps the cost of a guess
      flood off real subscribers, because valid fetches do not draw on it.
    * ``overall``: ``3000`` successful fetches a minute across all links, a
      backstop for the server's own capacity.
    * ``creations``: one workspace may create or rotate its link ``10`` times
      an hour.

    Each ``hit`` method returns None when allowed, otherwise the seconds to
    wait. The counts live in this process; with several workers each applies
    its own ceilings.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_tracked: int = 4096,
    ) -> None:
        """Create the three windows with their default budgets."""
        self.per_token = KeyedWindows(30, 60.0, max_tracked, clock)
        self.unknown = SlidingWindow(60, 60.0, clock)
        self.overall = SlidingWindow(3000, 60.0, clock)
        self.creations = KeyedWindows(10, 3600.0, max_tracked, clock)

    def check(self, key: str) -> int | None:
        """Count a fetch against the presented token's own budget."""
        return self.per_token.hit(key)

    @property
    def tracked(self) -> Mapping[str, object]:
        """Keys with a live per-token window (for tests and diagnostics)."""
        return self.per_token.tracked


def redact_feed_tokens(text: str) -> str:
    """Replace the token in every feed URL found in ``text``."""
    return _FEED_URL.sub(rf"\1{REDACTED}", text)


class RedactFeedTokens(logging.Filter):
    """Logging filter that removes feed tokens from a record's text and args.

    Server access logs write the request path, which for this route is the
    secret. Records are rewritten before any handler formats them. It handles
    uvicorn's positional arguments, gunicorn's mapping and a plain message.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact in place and keep the record."""
        if isinstance(record.msg, str):
            record.msg = redact_feed_tokens(record.msg)
        if isinstance(record.args, Mapping):
            record.args = {k: _redacted(v) for k, v in record.args.items()}
        elif isinstance(record.args, tuple):
            record.args = tuple(_redacted(value) for value in record.args)
        return True


def _redacted(value: object) -> object:
    """Redact a log argument when it is text; leave other types alone."""
    return redact_feed_tokens(value) if isinstance(value, str) else value


def install_log_redaction() -> None:
    """Attach :class:`RedactFeedTokens` to the web servers' access loggers.

    Safe to call repeatedly. It does not touch other loggers because the
    application itself never logs a token.
    """
    for name in ACCESS_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(item, RedactFeedTokens) for item in logger.filters):
            logger.addFilter(RedactFeedTokens())
