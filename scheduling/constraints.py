"""Student-declared planning constraints that stay hard until the student edits them.

A student can cap daily study time and block out extra periods ("I lost
Thursday evening") without importing a calendar file. The constraints belong to
one workspace and apply to every new draft and replan in it. They are part of
the input fingerprint, so editing them makes older drafts and approvals stale.
"""

import json
from datetime import timedelta
from hashlib import sha256
from typing import Annotated, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    model_validator,
)

from .models import BLOCK_MINUTES, BusyInterval, ScheduleRequest, as_utc

MAX_BLOCKED = 50
MAX_BLOCKED_SPAN = timedelta(days=14)
MINUTES_PER_DAY = 24 * 60

Label = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class BlockedTime(BaseModel):
    """A half-open period the student declared unavailable for study."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    start: AwareDatetime
    end: AwareDatetime
    label: Label = ""

    @model_validator(mode="after")
    def _check_span(self) -> Self:
        """Reject empty, reversed or unreasonably long periods."""
        try:
            start, end = as_utc(self.start), as_utc(self.end)
        except (OverflowError, ValueError) as error:
            raise ValueError(
                "Choose blocked times within the supported range."
            ) from error
        if end <= start:
            raise ValueError("A blocked period must end after it starts.")
        if self.end - self.start > MAX_BLOCKED_SPAN:
            raise ValueError("A blocked period can last at most 14 days.")
        return self


class StudentConstraints(BaseModel):
    """Hard limits the student chose for this workspace.

    ``daily_max_minutes`` of None leaves each day unrestricted. It must be a
    multiple of the 30-minute block so the limit means what the student sees.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    daily_max_minutes: StrictInt | None = Field(default=None, ge=0, le=MINUTES_PER_DAY)
    blocked: tuple[BlockedTime, ...] = Field(default=(), max_length=MAX_BLOCKED)

    @model_validator(mode="after")
    def _check_limit(self) -> Self:
        """Keep the daily limit aligned with whole study blocks."""
        limit = self.daily_max_minutes
        if limit is not None and limit % BLOCK_MINUTES:
            raise ValueError("The daily study limit must be a multiple of 30 minutes.")
        return self

    @property
    def is_empty(self) -> bool:
        """Report whether the student has declared no limits at all."""
        return self.daily_max_minutes is None and not self.blocked

    def fingerprint(self) -> str:
        """Hash the constraints in a stable form for input-revision checks."""
        data = {
            "daily_max_minutes": self.daily_max_minutes,
            # UTC instants, so "14:00Z" and "09:00-05:00" are the same period.
            "blocked": sorted(
                (as_utc(block.start).isoformat(), as_utc(block.end).isoformat())
                for block in self.blocked
            ),
        }
        return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def apply_constraints(
    request: ScheduleRequest, constraints: StudentConstraints
) -> ScheduleRequest:
    """Return a request with blocked periods as busy time and the daily limit set.

    Blocked periods become busy intervals, so the solver and the independent
    validator both enforce them. The rebuilt request revalidates every field.
    """
    busy = request.busy + tuple(
        BusyInterval(block.start, block.end) for block in constraints.blocked
    )
    return ScheduleRequest(
        start_date=request.start_date,
        timezone=request.timezone,
        now=request.now,
        tasks=request.tasks,
        busy=busy,
        study_windows=request.study_windows,
        daily_max_minutes=constraints.daily_max_minutes,
        completed_sessions=request.completed_sessions,
    )
