"""Session check-ins: how a planned work session went.

The solver plans in 30-minute blocks and the UI shows back-to-back blocks of
one assignment as a single session. A check-in is about that merged session,
so this module owns the merge and the stable session identity that both the
store and the HTTP layer share.

A check-in is recorded at most once per ``(owner, version_id, session_id)``:
the first answer wins and later attempts, even with another outcome, return it
unchanged. ``done`` logs the session's minutes, ``partly`` logs the minutes the
student chose and ``missed`` logs nothing.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args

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


@dataclass(frozen=True)
class CheckIn:
    """One recorded answer to "How did it go?" for a planned session.

    ``logged_minutes`` is the work actually added to the assignment, which can
    be less than the answer implies when the assignment had less left to do.
    """

    session_id: str
    task_id: str
    start: datetime
    end: datetime
    outcome: Outcome
    logged_minutes: int
