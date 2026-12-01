"""Expand VEVENTs in the selected local 14-day window and merge busy intervals.

The public entry point is :func:`busy_intervals`, a pure function that turns an
iCalendar file into sorted, non-overlapping, half-open UTC intervals. Every
user-facing failure is raised as :class:`CalendarError` (a ``ValueError``) with
a message that is safe to show to the student.
"""

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import recurring_ical_events
from icalendar import Calendar

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

WINDOW_DAYS = 14
MAX_EVENTS = 1500
SUBDAILY_FREQS = frozenset({"SECONDLY", "MINUTELY", "HOURLY"})
SUBDAILY_PARTS = ("BYSECOND", "BYMINUTE", "BYHOUR")


class CalendarError(ValueError):
    """A calendar problem whose message can be shown to the student."""


class BusyInterval(TypedDict):
    """Half-open busy span, both ends as UTC ISO 8601 strings."""

    start: str
    end: str


def zone(name: str) -> ZoneInfo:
    """Resolve an IANA time zone name.

    Raises:
        CalendarError: If ``name`` is not a known IANA zone.
    """
    try:
        return ZoneInfo(name)
    # Directory names such as "America" raise IsADirectoryError and over-long
    # names raise OSError, so both count as an unknown zone too.
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise CalendarError(
            "Choose a valid IANA time zone, such as America/New_York."
        ) from exc


def instant(value: date | datetime, tz: tzinfo) -> datetime:
    """Convert a calendar value to an aware UTC datetime.

    All-day dates start at local midnight, and floating (naive) times are
    interpreted in ``tz``.
    """
    if not isinstance(value, datetime):
        value = datetime.combine(value, time.min)
    if value.tzinfo is None:
        value = value.replace(tzinfo=tz)
    return value.astimezone(UTC)


def _parse(data: bytes | str) -> Calendar:
    """Parse iCalendar content and require a VCALENDAR at the top level.

    Raises:
        CalendarError: If the top-level component is not a VCALENDAR.
    """
    cal = Calendar.from_ical(data)
    if cal.name != "VCALENDAR":
        raise CalendarError("Expected a VCALENDAR file.")
    return cal


def _validate(events: list[Any]) -> None:
    """Reject events outside the supported scope before expanding recurrences."""
    if len(events) > MAX_EVENTS:
        raise CalendarError("Please import a smaller calendar.")
    for event in events:
        if event.errors or "DTSTART" not in event or "UID" not in event:
            raise CalendarError("A calendar event is missing valid dates or its UID.")
        for key in ("DTSTART", "DTEND", "RECURRENCE-ID"):
            prop = event.get(key)
            # icalendar leaves the value naive when it cannot resolve a TZID.
            if (
                prop
                and prop.params.get("TZID")
                and getattr(prop.dt, "tzinfo", None) is None
            ):
                raise CalendarError("Unknown calendar time zone.")
        for rule in (event.get("RRULE"), event.get("EXRULE")):
            if rule and (
                str(rule["FREQ"][0]) in SUBDAILY_FREQS
                or any(part in rule for part in SUBDAILY_PARTS)
            ):
                raise CalendarError(
                    "Subdaily recurrence is outside the supported calendar scope."
                )


def _merge(spans: Iterable[tuple[datetime, datetime]]) -> list[BusyInterval]:
    """Sort spans and merge any that overlap or touch."""
    merged: list[list[datetime]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [{"start": a.isoformat(), "end": b.isoformat()} for a, b in merged]


def busy_intervals(data: bytes | str, start: date, tz_name: str) -> list[BusyInterval]:
    """Return merged busy intervals for the 14 local days beginning at ``start``.

    Cancelled and transparent events are ignored, and events crossing the
    window edges are clipped to it.

    Args:
        data: Raw iCalendar (.ics) content.
        start: First local day of the planning window.
        tz_name: IANA zone used for the window and for floating/all-day events.

    Raises:
        CalendarError: If the zone is invalid or the calendar is malformed or
            uses unsupported features.
    """
    tz = zone(tz_name)
    try:
        lo = instant(start, tz)
        hi = instant(start + timedelta(days=WINDOW_DAYS), tz)
    except OverflowError as exc:
        raise CalendarError("Choose a start date within the supported range.") from exc
    try:
        cal = _parse(data)
        _validate(cal.walk("VEVENT"))
        spans = []
        # Date bounds cover floating and all-day events near UTC date boundaries.
        for item in recurring_ical_events.of(cal).between(
            start - timedelta(days=1), start + timedelta(days=WINDOW_DAYS + 1)
        ):
            if (
                str(item.get("STATUS", "")).upper() == "CANCELLED"
                or str(item.get("TRANSP", "")).upper() == "TRANSPARENT"
            ):
                continue
            begin = item.decoded("DTSTART")
            finish = (
                item.decoded("DTEND")
                if "DTEND" in item
                else begin + item.decoded("DURATION")
            )
            a, b = max(lo, instant(begin, tz)), min(hi, instant(finish, tz))
            if b > a:
                spans.append((a, b))
    except CalendarError:
        raise
    except Exception as exc:
        # Parser internals (including their ValueErrors) can echo file
        # contents, so they are replaced by a generic, student-safe message.
        raise CalendarError(
            "Invalid or unsupported calendar. Check the file and retry."
        ) from exc
    return _merge(spans)
