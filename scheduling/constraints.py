"""Student-declared planning constraints that stay hard until the student edits them.

A student can cap daily study time, restrict study to local hours ("only
08:00 to 22:00") and block out extra periods ("I lost Thursday evening")
without importing a calendar file. The constraints belong to one workspace and
apply to every new draft and replan in it. They are part of the input
fingerprint, so editing them makes older drafts and approvals stale.
"""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    model_validator,
)

from .models import (
    BLOCK_MINUTES,
    WINDOW_DAYS,
    BusyInterval,
    ScheduleRequest,
    TimeInterval,
    as_utc,
)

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

    ``study_start`` and ``study_end`` are local wall-clock times ("HH:MM",
    no offset) applied to every local day of the planning window in its time
    zone. Both or neither must be set, on whole or half hours, and they must
    differ. An end at or before the start wraps past midnight (22:00 to
    02:00). None for both leaves every hour available.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    daily_max_minutes: StrictInt | None = Field(default=None, ge=0, le=MINUTES_PER_DAY)
    blocked: tuple[BlockedTime, ...] = Field(default=(), max_length=MAX_BLOCKED)
    study_start: time | None = None
    study_end: time | None = None

    @model_validator(mode="after")
    def _check_limit(self) -> Self:
        """Keep the daily limit aligned with whole study blocks."""
        limit = self.daily_max_minutes
        if limit is not None and limit % BLOCK_MINUTES:
            raise ValueError("The daily study limit must be a multiple of 30 minutes.")
        return self

    @model_validator(mode="after")
    def _check_hours(self) -> Self:
        """Require paired, naive, half-hour-aligned and distinct study hours."""
        hours = (self.study_start, self.study_end)
        if hours.count(None) == 1:
            raise ValueError("Set both study hours or neither.")
        for value in hours:
            if value is None:
                continue
            if value.tzinfo is not None:
                raise ValueError("Study hours are local times without an offset.")
            if value.minute % BLOCK_MINUTES or value.second or value.microsecond:
                raise ValueError("Study hours must start on the hour or half hour.")
        if self.study_start is not None and self.study_start == self.study_end:
            raise ValueError("Study hours must start and end at different times.")
        return self

    @property
    def is_empty(self) -> bool:
        """Report whether the student has declared no limits at all."""
        return (
            self.daily_max_minutes is None
            and not self.blocked
            and self.study_start is None
        )

    def fingerprint(self) -> str:
        """Hash the constraints in a stable form for input-revision checks.

        Study hours join the hash only when set, so constraints saved before
        study hours existed keep their fingerprint.
        """
        data: dict[str, object] = {
            "daily_max_minutes": self.daily_max_minutes,
            # UTC instants, so "14:00Z" and "09:00-05:00" are the same period.
            "blocked": sorted(
                (as_utc(block.start).isoformat(), as_utc(block.end).isoformat())
                for block in self.blocked
            ),
        }
        if self.study_start is not None and self.study_end is not None:
            data["study_hours"] = [
                self.study_start.isoformat(),
                self.study_end.isoformat(),
            ]
        return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def study_windows(
        self, start_date: date, timezone: str
    ) -> tuple[TimeInterval, ...] | None:
        """Turn study hours into absolute windows covering the planning days.

        Each local day from the day before ``start_date`` (for windows that
        wrap past midnight) through the fourteenth day gets one window. Local
        times in a skipped DST hour resolve with the pre-transition offset.
        Returns None when no study hours are set.
        """
        if self.study_start is None or self.study_end is None:
            return None
        zone = ZoneInfo(timezone)
        wraps = self.study_end <= self.study_start
        windows: list[TimeInterval] = []
        for offset in range(-1, WINDOW_DAYS):
            day = start_date + timedelta(days=offset)
            end_day = day + timedelta(days=1) if wraps else day
            start = datetime.combine(day, self.study_start, zone).astimezone(UTC)
            end = datetime.combine(end_day, self.study_end, zone).astimezone(UTC)
            if end > start:
                windows.append(TimeInterval(start, end))
        return tuple(windows)


def _intersect(
    first: tuple[TimeInterval, ...], second: tuple[TimeInterval, ...]
) -> tuple[TimeInterval, ...]:
    """Return the nonempty overlaps of two sets of study windows."""
    overlaps: list[TimeInterval] = []
    for one in first:
        for two in second:
            start, end = max(one.start, two.start), min(one.end, two.end)
            if end > start:
                overlaps.append(TimeInterval(start, end))
    return tuple(overlaps)


def apply_constraints(
    request: ScheduleRequest, constraints: StudentConstraints
) -> ScheduleRequest:
    """Return a request with the student's limits applied as hard constraints.

    Blocked periods become busy intervals and study hours become study
    windows (intersected with any the request already has), so the solver
    and the independent validator both enforce them. The daily limit replaces
    the request's. The rebuilt request revalidates every field.
    """
    busy = request.busy + tuple(
        BusyInterval(block.start, block.end) for block in constraints.blocked
    )
    windows = request.study_windows
    hours = constraints.study_windows(request.start_date, request.timezone)
    if hours is not None:
        windows = hours if windows is None else _intersect(windows, hours)
    return replace(
        request,
        busy=busy,
        study_windows=windows,
        daily_max_minutes=constraints.daily_max_minutes,
    )
