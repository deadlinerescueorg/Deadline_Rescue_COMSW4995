"""Student-declared planning constraints that stay hard until the student edits them.

A student can cap daily study time, restrict study to local hours ("only
08:00 to 22:00"), block out extra periods ("I lost Thursday evening") and
protect rest (days off, meal times, "no study after 22:00") without importing
a calendar file. The constraints belong to one workspace and
apply to every new draft and replan in it. They are part of the input
fingerprint, so editing them makes older drafts and approvals stale.
"""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from typing import Annotated, Literal, Self, get_args
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictInt,
    StringConstraints,
    field_validator,
    model_validator,
)

from .models import (
    BLOCK_MINUTES,
    MAX_MEALS,
    WINDOW_DAYS,
    BusyInterval,
    MealWindow,
    RestRules,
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


Weekday = Literal[
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
]
WEEKDAYS: tuple[Weekday, ...] = get_args(Weekday)
# Wall-clock times travel as "HH:MM", as the UI's time inputs give them.
WallTime = Annotated[
    time, PlainSerializer(lambda value: value.strftime("%H:%M"), when_used="json")
]


class MealTime(BaseModel):
    """A protected local meal window, ``start`` to ``end`` on every day."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    start: WallTime
    end: WallTime

    @model_validator(mode="after")
    def _check_window(self) -> Self:
        """Apply the solver model's rules (tidy, ordered, within one day)."""
        MealWindow(self.start, self.end)
        return self


class RestSettings(BaseModel):
    """Rest the student protects: days off, meal times and study-time bounds.

    The API form of ``models.RestRules``, with weekday names instead of
    numbers. Everything defaults to off. ``rules`` builds the solver's value,
    and building it here validates the combination: at least one study day,
    at most three non-overlapping meals, and an earliest time before the
    latest. Days off are kept in week order without repeats, meals in time
    order.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    days_off: tuple[Weekday, ...] = Field(default=(), max_length=len(WEEKDAYS))
    meals: tuple[MealTime, ...] = Field(default=(), max_length=MAX_MEALS)
    no_study_after: WallTime | None = None
    no_study_before: WallTime | None = None

    @field_validator("days_off")
    @classmethod
    def _week_order(cls, days: tuple[Weekday, ...]) -> tuple[Weekday, ...]:
        """Drop repeats and sort Monday to Sunday."""
        return tuple(day for day in WEEKDAYS if day in days)

    @field_validator("meals")
    @classmethod
    def _time_order(cls, meals: tuple[MealTime, ...]) -> tuple[MealTime, ...]:
        """Sort meals by start time, as the solver model stores them."""
        return tuple(sorted(meals, key=lambda meal: meal.start))

    @model_validator(mode="after")
    def _check_rules(self) -> Self:
        """Reject combinations the solver model would refuse."""
        self.rules()
        return self

    @property
    def is_empty(self) -> bool:
        """Report whether no rest rule is set."""
        return self.rules().is_empty

    def rules(self) -> RestRules:
        """Return the rules as the solver and validator read them."""
        return RestRules(
            days_off=tuple(WEEKDAYS.index(day) for day in self.days_off),
            meals=tuple(MealWindow(meal.start, meal.end) for meal in self.meals),
            no_study_after=self.no_study_after,
            no_study_before=self.no_study_before,
        )


class StudentConstraints(BaseModel):
    """Hard limits the student chose for this workspace.

    ``daily_max_minutes`` of None leaves each day unrestricted. It must be a
    multiple of the 30-minute block so the limit means what the student sees.

    ``study_start`` and ``study_end`` are local wall-clock times ("HH:MM",
    no offset) applied to every local day of the planning window in its time
    zone. Both or neither must be set, on whole or half hours, and they must
    differ. An end at or before the start wraps past midnight (22:00 to
    02:00). None for both leaves every hour available.

    ``rest`` holds the student's rest rules (``RestSettings``), off by
    default, so limits saved before rest rules existed read as "no rest
    rules" without a schema change: the whole record is one JSON document.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    daily_max_minutes: StrictInt | None = Field(default=None, ge=0, le=MINUTES_PER_DAY)
    blocked: tuple[BlockedTime, ...] = Field(default=(), max_length=MAX_BLOCKED)
    study_start: time | None = None
    study_end: time | None = None
    rest: RestSettings = RestSettings()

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
            and self.rest.is_empty
        )

    def fingerprint(self) -> str:
        """Hash the constraints in a stable form for input-revision checks.

        Study hours and rest rules join the hash only when set, so
        constraints saved before either existed keep their fingerprint.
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
        rules = self.rest.rules()
        if not rules.is_empty:
            # The normalized rules, so equivalent settings hash alike.
            data["rest"] = {
                "days_off": list(rules.days_off),
                "meals": [
                    [meal.start.isoformat(), meal.end.isoformat()]
                    for meal in rules.meals
                ],
                "no_study_after": _iso(rules.no_study_after),
                "no_study_before": _iso(rules.no_study_before),
            }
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


def _iso(value: time | None) -> str | None:
    """Format an optional wall-clock time for hashing."""
    return None if value is None else value.isoformat()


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
    and the independent validator both enforce them. The daily limit and the
    rest rules replace the request's. The rebuilt request revalidates every
    field.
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
        rest=constraints.rest.rules(),
    )
