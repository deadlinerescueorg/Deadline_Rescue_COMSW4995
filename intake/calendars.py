"""Expand VEVENTs in the selected local 14-day window and merge busy intervals.

The public entry point is :func:`busy_intervals`, a pure function that turns an
iCalendar file into sorted, non-overlapping, half-open UTC intervals. Every
user-facing failure is raised as :class:`CalendarError` (a ``ValueError``) with
a message that is safe to show to the student.

Expansion work is bounded twice. :func:`recurrence_steps` estimates, before
expanding, how many rule periods the recurrence library will walk from each
DTSTART to the window (or until ``COUNT`` occurrences), and the file is
rejected when the total exceeds :data:`MAX_RECURRENCE_STEPS` (a daily rule from
year 1 would walk ~740,000 days). Rules that never match
(``BYMONTH=2;BYMONTHDAY=30``) make the library search to the year 9999
regardless of DTSTART, so the expansion also runs in a child process killed
after :data:`TIME_LIMIT_SECONDS` (see :mod:`intake.sandbox`).
"""

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import recurring_ical_events
from icalendar import Calendar, Component

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

from .sandbox import Budget, bounded

WINDOW_DAYS = 14
# recurring_ical_events compares date bounds with each event's own local time.
# UTC offsets range from -12 to +14 hours, so local dates can differ from the
# window zone's by up to 26 hours; two days of padding covers every pair.
PAD_DAYS = 2
MAX_EVENTS = 1500
# Total recurrence periods (days for DAILY, weeks for WEEKLY, ...) the library
# may walk across all rules. 100,000 daily periods expand in about 0.8 s, so
# this allows about 1.6 s: enough for some fifty daily events that began ten
# years ago.
MAX_RECURRENCE_STEPS = 200_000
TIME_LIMIT_SECONDS = 10.0
# Days per FREQ period; MONTHLY uses the shortest month to over-estimate.
PERIOD_DAYS = {"DAILY": 1, "WEEKLY": 7, "MONTHLY": 28, "YEARLY": 365}
INVALID = "Invalid or unsupported calendar. Check the file and retry."
# Calendar apps export repeating events with their original start date, so a
# shorter export range does not help; ending or removing old series does.
TOO_LONG = (
    "This calendar has too many repeating events that started many years ago. "
    "End or remove old repeating events, or import a calendar without them, "
    "and retry."
)
TIMED_OUT = (
    "The calendar took too long to read. End or remove old repeating events, "
    "or export only the calendars you need, and retry."
)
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


def _day(value: date | datetime) -> date:
    """Return the calendar date of a DATE or DATE-TIME value."""
    return value.date() if isinstance(value, datetime) else value


def recurrence_steps(
    freq: str, interval: int, first: date, last: date, count: int | None = None
) -> int:
    """Estimate the rule periods walked from ``first`` through ``last``.

    Args:
        freq: RRULE ``FREQ`` (subdaily values are rejected earlier).
        interval: RRULE ``INTERVAL`` (at least 1).
        first: The event's DTSTART date.
        last: The earlier of the rule's UNTIL and the padded window end.
        count: RRULE ``COUNT``, if any. The walk stops after that many
            occurrences, so a ten-occurrence rule from 1990 costs ten steps.
            (A rule whose BY* parts reject most periods can walk further; the
            child-process time limit covers that case.)
    """
    if last < first:
        return 0
    periods = (last - first).days // (PERIOD_DAYS[freq] * max(interval, 1)) + 1
    return periods if count is None else min(periods, max(count, 0))


def _parse(data: bytes | str) -> Calendar:
    """Parse iCalendar content and require a VCALENDAR at the top level.

    Raises:
        CalendarError: If the top-level component is not a VCALENDAR.
    """
    cal = Calendar.from_ical(data)
    if cal.name != "VCALENDAR":
        raise CalendarError("Expected a VCALENDAR file.")
    return cal


def _validate(events: list[Any], last: date) -> None:
    """Reject events outside the supported scope before expanding recurrences.

    Args:
        events: Parsed VEVENT components.
        last: Last (padded) date the expansion will reach.

    Raises:
        CalendarError: If the file is too large, malformed, uses subdaily
            recurrence or would need more than ``MAX_RECURRENCE_STEPS``.
    """
    if len(events) > MAX_EVENTS:
        raise CalendarError("Please import a smaller calendar.")
    steps = 0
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
            if not rule:
                continue
            freq = str(rule["FREQ"][0]).upper()
            if freq in SUBDAILY_FREQS or any(part in rule for part in SUBDAILY_PARTS):
                raise CalendarError(
                    "Subdaily recurrence is outside the supported calendar scope."
                )
            until = min([last, *(_day(u) for u in rule.get("UNTIL", []))])
            interval = int(rule.get("INTERVAL", [1])[0])
            counts = rule.get("COUNT")
            steps += recurrence_steps(
                freq,
                interval,
                _day(event["DTSTART"].dt),
                until,
                int(counts[0]) if counts else None,
            )
    if steps > MAX_RECURRENCE_STEPS:
        raise CalendarError(TOO_LONG)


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
    window edges are clipped to it. Expansion runs in a child process limited
    to ``TIME_LIMIT_SECONDS``.

    Args:
        data: Raw iCalendar (.ics) content.
        start: First local day of the planning window.
        tz_name: IANA zone used for the window and for floating/all-day events.

    Raises:
        CalendarError: If the zone is invalid, the calendar is malformed or
            uses unsupported features, or expansion exceeds its budget.
    """
    _window(start, zone(tz_name))
    budget = Budget(TIME_LIMIT_SECONDS, CalendarError, TIMED_OUT, INVALID)
    return bounded(expand, (data, start, tz_name), budget)


def _window(start: date, tz: tzinfo) -> tuple[datetime, datetime]:
    """Return the window's UTC bounds.

    Raises:
        CalendarError: If the window falls outside ``datetime``'s range.
    """
    try:
        return instant(start, tz), instant(start + timedelta(days=WINDOW_DAYS), tz)
    except OverflowError as exc:
        raise CalendarError("Choose a start date within the supported range.") from exc


def _address(value: object) -> str:
    """Return the lower-case address of a calendar user, without ``mailto:``."""
    text = str(value).strip().lower()
    return text.removeprefix("mailto:")


def is_free(item: Component, owner: str = "") -> bool:
    """Return whether an event leaves the student free.

    That is a cancelled event, one marked transparent (``TRANSP``) or shown as
    free by Outlook (``X-MICROSOFT-CDO-BUSYSTATUS:FREE``), and an invitation
    the student declined.

    ``owner`` is the address of the calendar's owner (Google exports it as
    ``X-WR-CALNAME``; Outlook and Apple put a display name there, which is
    ignored). When it is known, the student's own reply decides: an event the
    student organised stays busy however many guests decline it, and only the
    student's own ``DECLINED`` frees it.

    When no attendee can be identified as the student, a file with an
    ``ORGANIZER`` cannot say whether the student organised the event (guests
    declining it) or was invited to it. The event stays busy, the safe side,
    unless the organizer's own ``PARTSTAT`` is ``DECLINED``. An event with no
    organizer is a declined invitation only when every guest declined.
    """
    if (
        str(item.get("STATUS", "")).upper() == "CANCELLED"
        or str(item.get("TRANSP", "")).upper() == "TRANSPARENT"
        or str(item.get("X-MICROSOFT-CDO-BUSYSTATUS", "")).upper() == "FREE"
    ):
        return True
    organizer = _address(item.get("ORGANIZER", ""))
    guests = item.get("ATTENDEE", [])
    if not isinstance(guests, list):
        guests = [guests]

    def declined(attendees: list[Any]) -> bool:
        """Whether any of these attendees replied ``DECLINED``."""
        return any(
            str(g.params.get("PARTSTAT", "")).upper() == "DECLINED" for g in attendees
        )

    if "@" in owner:
        # The student's own reply decides; the organizer who is not listed as a
        # guest has no reply and is attending their own event.
        mine = [g for g in guests if _address(g) == owner]
        if mine or owner == organizer:
            return declined(mine)
    if organizer:
        # Nobody is known to be the student, so the guests' replies say nothing
        # about the student; only the organizer's own reply can free the event.
        return declined([g for g in guests if _address(g) == organizer])
    return bool(guests) and all(
        str(g.params.get("PARTSTAT", "")).upper() == "DECLINED" for g in guests
    )


def expand(job: tuple[bytes | str, date, str]) -> list[BusyInterval]:
    """Expand a calendar in-process; :func:`busy_intervals` bounds the call.

    Args:
        job: ``(data, start, tz_name)`` as passed to :func:`busy_intervals`.

    Raises:
        CalendarError: As for :func:`busy_intervals`, except the time limit.
    """
    data, start, tz_name = job
    tz = zone(tz_name)
    lo, hi = _window(start, tz)
    first = start - timedelta(days=PAD_DAYS)
    last = start + timedelta(days=WINDOW_DAYS + PAD_DAYS)
    try:
        cal = _parse(data)
        _validate(cal.walk("VEVENT"), last)
        spans = []
        owner = _address(cal.get("X-WR-CALNAME", ""))
        # Date bounds cover floating, all-day and far-offset events near the
        # window edges; exact clipping happens below.
        for item in recurring_ical_events.of(cal).between(first, last):
            if is_free(item, owner):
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
        raise CalendarError(INVALID) from exc
    return _merge(spans)
