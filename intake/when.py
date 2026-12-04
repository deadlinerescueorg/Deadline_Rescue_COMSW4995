"""Dates, clock times and time zones read from syllabus text.

Everything here is about turning the words after a due cue into a local
deadline: the :data:`DATE`, :data:`CLOCK` and :data:`ZONE` patterns,
:func:`clock` (conservative 12/24-hour reading), :func:`source_zone` and
:func:`convert` (named zones to the workspace zone), and :func:`deadline`,
which returns ``(due, note)`` and leaves ``due`` empty whenever the source is
ambiguous. The ``NOTE_*`` strings are the reviewer notes shown beside a draft.
:mod:`intake.documents` re-exports these names for existing importers.
"""

import re
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

from dateutil.parser import parse

MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?"
    r"|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
DATE = re.compile(
    rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}"
    rf"|{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?"
    # "29 November 2026": the year is required so "Lab 3 Mar 12" keeps March 12.
    rf"|\d{{1,2}}(?:st|nd|rd|th)?[ \t]+{MONTH}\.?,?\s+\d{{4}})(?![\dA-SU-Z])",
    re.IGNORECASE,
)
# A numeric date with a two-digit year ("11/29/26"), which DATE does not read.
SHORT_YEAR_DATE = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2}(?![\d/])")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# One clock time: "noon", "midnight", "5 PM", "11:59 p.m.", "12:00 noon" or a
# bare "17:00". Groups are interpreted by clock().
TIME = (
    r"(?:(?P<word>noon|midnight)"
    r"|(?P<hour>\d{1,2})(?::(?P<minute>[0-5]\d))?"
    r"(?:\s*(?P<meridiem>[ap])\.?\s?m\b\.?|\s*(?P<noon>noon)\b)?)"
)
# A time right after the date: "Nov 29, 2026 at 5 PM", "2026-11-29T16:30".
CLOCK = re.compile(
    rf"^[\s,]*(?:T|@|(?:at|by|before)\b)?\s*{TIME}(?![\w:])", re.IGNORECASE
)
# Abbreviations are case-sensitive, so "et al." is not Eastern Time; only the
# spelled-out names ignore case. ``(?-i:...)`` and ``(?i:...)`` scope the flag
# whatever the enclosing pattern uses.
ZONE = (
    r"\(?\s*(?:(?-i:(?:UTC|GMT)(?:\s*[+-]\d{1,2}(?::?\d{2})?)?|Z|[ECMP][DS]?T)"
    r"|(?i:(?:Eastern|Central|Mountain|Pacific)(?:\s+(?:Standard|Daylight))?"
    r"(?:\s+Time)?))\b\)?|[+-]\d{2}:?\d{2}"
)
# "5 PM ET" and "5 PM, Eastern" both name a zone.
ZONE_SUFFIX = re.compile(rf"[\s,]*(?:{ZONE})")
WEEKDAY = r"(?:Mon|Tues?|Wed(?:nes)?|Thu(?:rs?)?|Fri|Sat(?:ur)?|Sun)(?:day)?\.?"
# A time right before the date: "11:59 PM on Nov 29", "by noon on Monday, ...".
CLOCK_BEFORE = re.compile(
    rf"(?:^|[\s(])(?:at\s+|by\s+)?{TIME}(?P<zone>[\s,]*(?:{ZONE}))?"
    rf"[\s,]*(?:on\s+)?(?:{WEEKDAY},?\s+)?$",
    re.IGNORECASE,
)
# A relative date right after a due cue: "due next Friday", "due tomorrow".
RELATIVE = re.compile(
    rf"(?:(?:next|this|on)\s+)?{WEEKDAY}(?!\w)|(?:tomorrow|tonight|today)\b",
    re.IGNORECASE,
)
# General names follow daylight saving on the deadline's date; "Standard" and
# "Daylight" names must match it (see source_zone).
REGIONS = {
    "E": "America/New_York",
    "C": "America/Chicago",
    "M": "America/Denver",
    "P": "America/Los_Angeles",
}
OFFSET = re.compile(r"(?:UTC|GMT)? ?([+-])(\d{1,2})(?::?(\d{2}))?")
# Real UTC offsets run from -12:00 to +14:00.
MAX_OFFSET_HOURS = 14

MONTHS_PER_YEAR = 12
MINUTES_PER_HOUR = 60
# The confirm endpoint accepts at most two weeks of effort per task.
MAX_EFFORT_MINUTES = 20_160
HOURS_PER_HALF_DAY = 12
HOURS_PER_DAY = 24
NOON = 12
# Reviewer notes shown beside each candidate.
NOTE_MISSING = "Enter the full deadline, including its local time."
NOTE_MULTIPLE = "Multiple dates found. Check the source before choosing a deadline."
NOTE_ZONED = (
    "Source specifies a time zone. "
    "Convert to the workspace time zone before confirming."
)
NOTE_AMBIGUOUS = (
    "Numeric date order is ambiguous. Check the source before choosing a deadline."
)
NOTE_MERIDIEM = (
    "The source time has no AM or PM. Check the source and enter the full time."
)
NOTE_MIDNIGHT = (
    "“Midnight” (12 AM) can mean the start or end of the day. "
    "Check the source before choosing a deadline."
)
NOTE_SHORT_YEAR = (
    "The date has a two-digit year. Enter the full deadline with a four-digit year."
)
NOTE_VERIFY = "Verify the deadline in the selected time zone."


def clock(match: re.Match[str], iso: bool) -> tuple[int, int] | str:
    """Interpret a :data:`TIME` match as a 24-hour ``(hour, minute)``.

    Args:
        match: A match of a pattern embedding :data:`TIME`.
        iso: Whether the date was written as ``YYYY-MM-DD``, which implies a
            24-hour clock.

    Returns:
        ``(hour, minute)``, or the reviewer note explaining why the time cannot
        be pre-filled (:data:`NOTE_MERIDIEM`, :data:`NOTE_MIDNIGHT` or
        :data:`NOTE_MISSING` for an impossible time).
    """
    word = (match["word"] or "").lower()
    if word:
        return (NOON, 0) if word == "noon" else NOTE_MIDNIGHT
    half = "n" if match["noon"] else (match["meridiem"] or "").lower()
    if half:
        return twelve_hour(int(match["hour"]), int(match["minute"] or 0), half)
    return twenty_four_hour(match["hour"], match["minute"], iso)


def twelve_hour(hour: int, minute: int, half: str) -> tuple[int, int] | str:
    """Convert a 12-hour time; ``half`` is ``"a"``, ``"p"`` or ``"n"`` (noon).

    Returns:
        ``(hour, minute)`` on a 24-hour clock, :data:`NOTE_MIDNIGHT` for
        ``12:00 AM`` (like "midnight", it could start or end the day), or
        :data:`NOTE_MISSING` for an impossible value such as ``13 PM`` or
        ``5 noon``.
    """
    if half == "n":
        return (NOON, 0) if (hour, minute) == (NOON, 0) else NOTE_MISSING
    if not 1 <= hour <= HOURS_PER_HALF_DAY:
        return NOTE_MISSING
    if (half, hour, minute) == ("a", HOURS_PER_HALF_DAY, 0):
        return NOTE_MIDNIGHT
    return hour % HOURS_PER_HALF_DAY + HOURS_PER_HALF_DAY * (half == "p"), minute


def twenty_four_hour(
    digits: str, minutes: str | None, iso: bool
) -> tuple[int, int] | str:
    """Accept a time without AM/PM only when it is clearly on a 24-hour clock.

    ``17:00`` and ``09:00`` (leading zero) qualify, as does any time after an
    ISO date. ``5:00`` could be morning or evening.

    Returns:
        ``(hour, minute)``, :data:`NOTE_MERIDIEM` when AM/PM is needed, or
        :data:`NOTE_MISSING` when there is no valid time at all.
    """
    hour = int(digits)
    if minutes is None or hour >= HOURS_PER_DAY:
        # A bare number such as "2026 5" is not a time.
        return NOTE_MISSING
    if iso or hour > HOURS_PER_HALF_DAY or digits.startswith("0"):
        return hour, int(minutes)
    return NOTE_MERIDIEM


def source_zone(text: str, wall: datetime) -> tzinfo | None:
    """Resolve a zone named in the source for a deadline at local ``wall`` time.

    ``UTC``, ``GMT``, ``Z`` and numeric offsets are exact. ``ET``, ``Eastern``
    and ``Eastern Time`` (likewise Central, Mountain and Pacific) mean the
    region's civil time, so daylight saving follows the date. ``EST`` or
    ``Eastern Standard Time`` only resolves when standard time is in effect on
    that date, and ``EDT`` or ``Eastern Daylight`` only during daylight saving:
    sources often write "EST" all year, so a mismatch is left for review.

    Returns:
        The zone, or ``None`` when the name is ambiguous for that date.
    """
    # Collapse whitespace first so the offset pattern needs at most one space.
    name = " ".join(text.strip(" ,()").upper().split())
    if name in {"UTC", "GMT", "Z"}:
        return UTC
    offset = OFFSET.fullmatch(name)
    if offset:
        hours, minutes = int(offset[2]), int(offset[3] or 0)
        if hours > MAX_OFFSET_HOURS or minutes >= MINUTES_PER_HOUR:
            return None
        sign = -1 if offset[1] == "-" else 1
        return timezone(sign * timedelta(hours=hours, minutes=minutes))
    words = name.split()
    region = ZoneInfo(REGIONS[name[0]])
    if len(words) == 1 and len(name) == len("EST") and name[1] in "SD":
        kind = name[1]
    elif len(words) > 1 and words[1] in {"STANDARD", "DAYLIGHT"}:
        kind = words[1][0]
    else:
        return region
    daylight = bool(wall.replace(tzinfo=region).dst())
    return region if daylight == (kind == "D") else None


def convert(wall: datetime, text: str, workspace: ZoneInfo) -> datetime | None:
    """Convert a source-zone wall time to a naive wall time in ``workspace``.

    Returns:
        The converted time, or ``None`` when the source zone is ambiguous or
        either wall time is skipped or repeated by a daylight-saving change.
    """
    source = source_zone(text, wall)
    if source is None:
        return None
    aware = wall.replace(tzinfo=source)
    if aware.utcoffset() != aware.replace(fold=1).utcoffset():
        return None
    local = aware.astimezone(workspace)
    # astimezone sets fold=1 for the second occurrence of a repeated hour, so
    # compare both folds rather than the result with fold=1.
    if local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
        return None
    return local.replace(tzinfo=None)


def undated_note(dates: list[re.Match[str]], tail: str) -> str:
    """Explain why ``tail`` does not hold exactly one readable date."""
    if dates:
        return NOTE_MULTIPLE
    return NOTE_SHORT_YEAR if SHORT_YEAR_DATE.search(tail) else NOTE_MISSING


def deadline(tail: str, workspace: ZoneInfo | None = None) -> tuple[str, str]:
    """Infer a local deadline from the text that follows a due cue.

    Args:
        tail: Text after the due cue (or the whole excerpt).
        workspace: The student's zone. A deadline in a named source zone is
            converted to it; without it, such deadlines are left for review.

    Returns:
        ``(due, note)`` where ``due`` is ``""`` unless exactly one dated,
        timed, unambiguous deadline is present.
    """
    dates = list(DATE.finditer(tail))
    if len(dates) != 1:
        return "", undated_note(dates, tail)
    found = dates[0]
    after = tail[found.end() :]
    time = CLOCK.match(after)
    before = None if time else CLOCK_BEFORE.search(tail[: found.start()])
    match = time or before
    numeric = found[0].split("/")[:2] if "/" in found[0] else []
    suffix = ZONE_SUFFIX.match(after[time.end() :] if time else after)
    named = before["zone"] if before and before["zone"] else suffix and suffix[0]
    when: tuple[int, int] | str = NOTE_MISSING
    if named and workspace is None:
        when = NOTE_ZONED
    elif numeric and all(int(n) <= MONTHS_PER_YEAR for n in numeric):
        # 01/02/2027 could be January 2 or February 1.
        when = NOTE_AMBIGUOUS
    elif match and re.search(r"\d{4}", found[0]):
        when = clock(match, bool(ISO_DATE.fullmatch(found[0])))
    if isinstance(when, str):
        return "", when
    try:
        day = parse(found[0])
    except ValueError:
        return "", NOTE_MISSING
    due = day.replace(hour=when[0], minute=when[1], second=0, microsecond=0)
    if named and workspace is not None:
        converted = convert(due, named, workspace)
        if converted is None:
            return "", NOTE_ZONED
        note = (
            f"Converted from {named.strip(' ,()')} to {workspace.key}. "
            "Verify the deadline."
        )
        return converted.isoformat(timespec="minutes"), note
    return due.isoformat(timespec="minutes"), NOTE_VERIFY
