"""Session check-ins: how a planned work session went.

The solver plans in 30-minute blocks and the UI shows back-to-back blocks of
one assignment as a single session. A check-in is about that merged session,
so this module owns the merge and the stable session identity that both the
store and the HTTP layer share.

A check-in is recorded at most once per ``(owner, version_id, session_id)``:
the first answer wins and later attempts, even with another outcome, return it
unchanged. ``done`` logs the session's minutes, ``partly`` logs the minutes the
student chose and ``missed`` logs nothing.

Logged work is progress against the estimate and is capped at what the
assignment has left, because the planner and the validator rely on it never
exceeding the estimate. A check-in made from the focus timer also stores
``actual_minutes``, the time the timer really measured. It is kept apart from
the logged minutes and never touches progress; pace learning reads it so that
sessions which ran long (or finished early) teach the true pace.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from math import ceil
from typing import Literal, get_args
from zoneinfo import ZoneInfo

from .models import Session, as_utc

Outcome = Literal["done", "partly", "missed"]
OUTCOMES: tuple[str, ...] = get_args(Outcome)


def session_id_for(task_id: str, start: datetime) -> str:
    """Name a session by its assignment and UTC start, e.g. ``abc@20261125T140000Z``."""
    return f"{task_id}@{as_utc(start):%Y%m%dT%H%M%SZ}"


def session_blocks(sessions: Iterable[Session]) -> list[Session]:
    """Join back-to-back blocks of the same assignment into whole sessions.

    Mirrors ``mergeSessions`` in the UI, so a session here is exactly one card
    on the week grid. The result is in start order and in UTC.
    """
    merged: list[Session] = []
    for block in sorted(sessions, key=lambda s: as_utc(s.start)):
        start, end = as_utc(block.start), as_utc(block.end)
        last = merged[-1] if merged else None
        if last is not None and last.task_id == block.task_id and last.end == start:
            merged[-1] = Session(last.task_id, last.start, end)
        else:
            merged.append(Session(block.task_id, start, end))
    return merged


def split_by_local_day(
    start: datetime, minutes: int, timezone: str
) -> list[tuple[datetime, int]]:
    """Share ``minutes`` of a session starting at ``start`` among local days.

    The work is taken from the start of the session onward, so a session from
    23:30 to 00:30 with 45 minutes done is 30 minutes on the first day and 15
    on the next. Day boundaries are local midnights of the IANA ``timezone``
    computed with ``zoneinfo`` (so a 23- or 25-hour DST day is handled), and
    elapsed time is measured in UTC. Returns ``(instant, minutes)`` pieces in
    order, each stamped with the UTC instant its work begins at, which lies
    inside the session; empty when ``minutes`` is 0.
    """
    zone = ZoneInfo(timezone)
    cursor = as_utc(start)
    left = minutes
    pieces: list[tuple[datetime, int]] = []
    while left > 0:
        local = cursor.astimezone(zone)
        midnight = datetime.combine(local.date() + timedelta(days=1), time(), zone)
        # A skipped midnight resolves to an earlier instant (and ``as_utc`` would
        # refuse it); never stall on it.
        while midnight.astimezone(UTC) <= cursor:
            midnight += timedelta(days=1)
        gap = midnight.astimezone(UTC) - cursor
        take = min(left, max(1, ceil(gap.total_seconds() / 60)))
        pieces.append((cursor, take))
        cursor += timedelta(minutes=take)
        left -= take
    return pieces


@dataclass(frozen=True)
class CheckIn:
    """One recorded answer to "How did it go?" for a planned session.

    ``logged_minutes`` is the work actually added to the assignment, which can
    be less than the answer implies when the assignment had less left to do.
    ``actual_minutes`` is the focus timer's measure of the time really spent
    (pauses excluded), or ``None`` for a check-in made without the timer. It
    is never capped by the estimate and never logged as progress.
    """

    session_id: str
    task_id: str
    start: datetime
    end: datetime
    outcome: Outcome
    logged_minutes: int
    actual_minutes: int | None = None
