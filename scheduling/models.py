"""Scheduling inputs and work sessions, independent of storage and OR-Tools."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WINDOW_DAYS = 14
BLOCK_MINUTES = 30
BLOCK = timedelta(minutes=BLOCK_MINUTES)


def as_utc(value: datetime) -> datetime:
    """Convert a real, timezone-aware instant to UTC."""
    zone = value.tzinfo
    if zone is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware timestamp is required.")
    utc = value.astimezone(UTC)
    if utc.astimezone(zone).replace(tzinfo=None) != value.replace(tzinfo=None):
        raise ValueError("The timestamp falls in a skipped local clock hour.")
    return utc


@dataclass(frozen=True)
class BusyInterval:
    """A fixed commitment as a half-open UTC interval."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        """Normalize both instants and reject empty or reversed intervals."""
        start, end = as_utc(self.start), as_utc(self.end)
        if end <= start:
            raise ValueError("A busy interval must end after it starts.")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)


@dataclass(frozen=True)
class Task:
    """An in-scope confirmed task with its remaining study time in minutes."""

    id: str
    due: datetime
    remaining_minutes: int

    def __post_init__(self) -> None:
        """Validate the task identifier, effort and deadline."""
        if not self.id.strip():
            raise ValueError("A task identifier is required.")
        if self.remaining_minutes < 0:
            raise ValueError("Remaining minutes cannot be negative.")
        object.__setattr__(self, "due", as_utc(self.due))

    @property
    def required_blocks(self) -> int:
        """Return the remaining effort rounded up to whole 30-minute blocks."""
        return (self.remaining_minutes + BLOCK_MINUTES - 1) // BLOCK_MINUTES


@dataclass(frozen=True)
class ScheduleRequest:
    """Confirmed hard inputs for the 14 local days beginning on start_date."""

    start_date: date
    timezone: str
    now: datetime
    tasks: tuple[Task, ...]
    busy: tuple[BusyInterval, ...] = ()
    window_start: datetime = field(init=False)
    window_end: datetime = field(init=False)

    def __post_init__(self) -> None:
        """Resolve the local boundaries in UTC and validate task uniqueness."""
        try:
            zone = ZoneInfo(self.timezone)
            last_day = self.start_date + timedelta(days=WINDOW_DAYS)
            start = datetime.combine(self.start_date, time.min, zone).astimezone(UTC)
            end = datetime.combine(last_day, time.min, zone).astimezone(UTC)
        except (ZoneInfoNotFoundError, OSError, OverflowError, ValueError) as exc:
            raise ValueError(
                "Choose a supported planning date and IANA time zone."
            ) from exc
        if len({task.id for task in self.tasks}) != len(self.tasks):
            raise ValueError("Task identifiers must be unique.")
        object.__setattr__(self, "now", as_utc(self.now))
        object.__setattr__(self, "window_start", start)
        object.__setattr__(self, "window_end", end)


@dataclass(frozen=True)
class Session:
    """One proposed work block whose values will be checked by the validator."""

    task_id: str
    start: datetime
    end: datetime
