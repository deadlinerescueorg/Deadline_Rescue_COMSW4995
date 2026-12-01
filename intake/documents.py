"""Offline, evidence-preserving extraction. Candidate fields are always editable.

:func:`extract` scans plain-text pages line by line, groups lines into
assignment candidates, and keeps the original excerpt next to every draft so
the student can verify it. A deadline is only pre-filled when the source names
exactly one unambiguous date with a year and a local time; otherwise ``due`` is
empty and ``note`` explains what the student must check.

Clock times are read conservatively (see :func:`clock`): ``11:59 p.m.``,
``5 PM``, ``noon`` and 24-hour times such as ``17:00``, ``09:00`` or any time
after an ISO ``YYYY-MM-DD`` date are accepted; a bare ``5:00`` could be morning
or evening and ``midnight`` (or ``12 AM``) could start or end the day, so both
are left for review. A time may follow the date (``Nov 29, 2026 at 5 PM``) or directly
precede it (``11:59 PM on Nov 29, 2026``).

A deadline in a named zone (``5 PM ET``, ``11 PM PST``, ``17:00 UTC``) is
converted to the workspace zone when the caller passes one (see
:func:`source_zone` for which names convert); without it, or when the name is
ambiguous for that date, the student converts it. An effort estimate stated in
the source (``Expect about 4 hours``, ``should take 2-3 hours``) pre-fills
``minutes``; see :func:`effort`.
"""

import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from io import BytesIO
from uuid import uuid4
from zoneinfo import ZoneInfo

from dateutil.parser import parse
from pypdf import PdfReader

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

from .calendars import CalendarError, zone
from .sandbox import Budget, bounded

MAX_TEXT = 80_000
MAX_PAGES = 50
# Decoded content-stream bytes per page and per document. A dense text page is
# typically 10-60 KB; pypdf interprets roughly 120 KB of operators per second.
MAX_PAGE_CONTENT = 512 * 1024
MAX_CONTENT = 4 * 1024 * 1024
TIME_LIMIT_SECONDS = 15.0
PDF_UNREADABLE = "The PDF could not be read. Try pasting its text."
PDF_TIMED_OUT = (
    "The PDF took too long to read. Paste the assignment instructions instead."
)
MAX_CANDIDATES = 100
MAX_TITLE = 200
# Department code, optional school/section letters and a catalogue number,
# e.g. "COMS W4111" or "HIST UN2001". Room numbers ("CSB 451") and standards
# ("ISO 8601") share this shape, so a code only sets the course when it opens a
# line (see COURSE_LINE).
COURSE = re.compile(r"\b[A-Z]{2,6}\s*[A-Z]{0,2}\d{3,4}[A-Z]?\b")
COURSE_LINE = re.compile(rf"^{COURSE.pattern}")
TASK = re.compile(
    r"\b(?:problem set|assignment|homework|lab|essay|report|project|quiz|exam"
    r"|draft|worksheet|presentation|reflection|paper|pset|hw)\b",
    re.IGNORECASE,
)
DUE = re.compile(
    r"\b(?:due(?:\s+(?:date|by|on))?|deadline|submit\s+by|hand\s+in\s+by)\b"
    r"\s*[:–-]?\s*",
    re.IGNORECASE,
)
MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?"
    r"|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
DATE = re.compile(
    rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}"
    rf"|{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?)(?![\dA-SU-Z])",
    re.IGNORECASE,
)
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
ZONE = (
    r"\(?\s*(?:(?:UTC|GMT)(?:\s*[+-]\d{1,2}(?::?\d{2})?)?|Z|[ECMP][DS]?T"
    r"|(?:Eastern|Central|Mountain|Pacific)(?:\s+(?:Standard|Daylight))?"
    r"(?:\s+Time)?)\b\)?|[+-]\d{2}:?\d{2}"
)
# "5 PM ET" and "5 PM, Eastern" both name a zone.
ZONE_SUFFIX = re.compile(rf"[\s,]*(?:{ZONE})", re.IGNORECASE)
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
HEADING = re.compile(r"Course:\s*(.+)", re.IGNORECASE)
# Imperative instructions such as "Submit your report online" belong to the
# preceding assignment, even when they repeat its name.
CONTINUATION = re.compile(
    r"^(?:submit|upload|bring|include|write|read|complete|your|the|this)\b",
    re.IGNORECASE,
)


# An effort estimate: a cue ("expect", "should take", "estimated time:",
# "plan for", a leading "~"), an optional hedge and a duration or range.
# Durations without a cue ("within 48 hours", "30 minutes before your
# section", "lectures run 75 minutes") are not estimates.
QUANTITY = (
    r"(?P<low>\d+(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(?P<high>\d+(?:\.\d+)?))?"
    r"\s*(?P<unit>hours?|hrs?|h|minutes?|mins?)\b"
)
EFFORT = re.compile(
    r"(?:\b(?:expect(?:ed)?(?:\s+to\s+(?:spend|take))?"
    r"|estimated?(?:\s+(?:time|effort|workload))?\s*:?"
    r"|time\s+estimate\s*:?|should\s+take|will\s+take|plan\s+(?:on|for)"
    r"|takes?(?=\s+(?:about|around|roughly|approximately)))\s+"
    r"(?:(?:about|around|roughly|approximately|approx\.?|up\s+to)\s+)?|~\s*)"
    rf"{QUANTITY}",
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
NOTE_VERIFY = "Verify the deadline in the selected time zone."
NOTE_EFFORT = "Effort estimate taken from the source. Check it before confirming."


class DocumentError(ValueError):
    """A document problem whose message can be shown to the student."""


class Candidate(TypedDict):
    """Draft assignment awaiting student review.

    ``due`` is a naive local ISO datetime (``YYYY-MM-DDTHH:MM``) or ``""`` when
    the student must supply it. ``minutes`` is ``None`` unless the source states
    an effort estimate (see :func:`effort`); the student can always change it.
    """

    id: str
    title: str
    course: str
    due: str
    minutes: int | None
    priority: str
    source: str
    page: int
    excerpt: str
    note: str
    needs_date_review: bool


def pdf_pages(data: bytes) -> list[str]:
    """Return the selectable text of each page of a PDF.

    Reading runs in a child process limited to ``TIME_LIMIT_SECONDS`` (see
    :func:`read_pdf` for the size limits checked inside it).

    Raises:
        DocumentError: If the bytes are not a readable, unlocked, text-bearing
            PDF within the page, content, text and time limits.
    """
    if not data.startswith(b"%PDF-"):
        raise DocumentError("Choose a selectable-text PDF.")
    budget = Budget(TIME_LIMIT_SECONDS, DocumentError, PDF_TIMED_OUT, PDF_UNREADABLE)
    return bounded(read_pdf, data, budget)


def read_pdf(data: bytes) -> list[str]:
    """Read PDF text in-process; :func:`pdf_pages` bounds the call.

    Before extracting a page's text, its decoded content stream is measured:
    a few kilobytes of compressed operators can inflate to megabytes that take
    pypdf tens of seconds per page to interpret.

    Raises:
        DocumentError: As for :func:`pdf_pages`, except the time limit.
    """
    try:
        pages = _extract_pages(PdfReader(BytesIO(data)))
    except DocumentError:
        raise
    except Exception as exc:
        # pypdf failures (including its ValueErrors) are not student-friendly.
        raise DocumentError(PDF_UNREADABLE) from exc
    if not any(p.strip() for p in pages):
        raise DocumentError(
            "No selectable text was found. Paste the assignment instructions."
        )
    return pages


def _extract_pages(reader: PdfReader) -> list[str]:
    """Extract each page's text, measuring its content stream first.

    Raises:
        DocumentError: If the PDF is locked, too long, or a page is too
            complex, or the text is too long.
    """
    if reader.is_encrypted or len(reader.pages) > MAX_PAGES:
        raise DocumentError(f"Use an unlocked PDF with at most {MAX_PAGES} pages.")
    pages = []
    size = content_size = 0
    for number, page in enumerate(reader.pages, 1):
        stream = page.get_contents()
        page_content = len(stream.get_data()) if stream is not None else 0
        content_size += page_content
        if page_content > MAX_PAGE_CONTENT or content_size > MAX_CONTENT:
            raise DocumentError(
                f"Page {number} is too complex to read. "
                "Paste the assignment instructions instead."
            )
        content = page.extract_text() or ""
        size += len(content)
        if size > MAX_TEXT:
            raise DocumentError("Use a shorter PDF or paste the relevant section.")
        pages.append(content)
    return pages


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
        return "", NOTE_MULTIPLE if dates else NOTE_MISSING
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


def effort(text: str) -> int | None:
    """Return the effort estimate stated in ``text``, in minutes.

    A range ("2-3 hours") uses its upper bound, so the plan budgets enough
    time. Two different estimates, zero, or more than two weeks of work are
    left for the student.
    """
    found = set()
    for match in EFFORT.finditer(text):
        amount = float(match["high"] or match["low"])
        hours = match["unit"].lower().startswith("h")
        minutes = amount * (MINUTES_PER_HOUR if hours else 1)
        # Checked before rounding: a huge number parses as infinity.
        if not 0 < minutes <= MAX_EFFORT_MINUTES:
            return None
        found.add(round(minutes))
    return found.pop() if len(found) == 1 else None


def candidate(
    lines: list[str],
    course: str,
    source: str,
    page: int,
    workspace: ZoneInfo | None = None,
) -> Candidate:
    """Build a reviewable candidate from the lines describing one assignment."""
    excerpt = "\n".join(lines)
    due = DUE.search(excerpt)
    when, note = deadline(excerpt[due.end() :] if due else excerpt, workspace)
    minutes = effort(excerpt)
    if minutes is not None:
        note = f"{note} {NOTE_EFFORT}"
    title = DUE.split(lines[0], maxsplit=1)[0]
    title = COURSE_LINE.sub("", title).strip(" #•|:–—-\t")
    return {
        "id": str(uuid4()),
        "title": title[:MAX_TITLE],
        "course": course,
        "due": when,
        "minutes": minutes,
        "priority": "normal",
        "source": source,
        "page": page,
        "excerpt": excerpt,
        "note": note,
        "needs_date_review": not bool(when),
    }


def workspace_zone(name: str | None) -> ZoneInfo | None:
    """Resolve the workspace zone passed to :func:`extract`.

    Raises:
        DocumentError: If ``name`` is not a known IANA zone.
    """
    if name is None:
        return None
    try:
        return zone(name)
    except CalendarError as exc:
        raise DocumentError(str(exc)) from exc


def extract(
    pages: Sequence[str], source: str, timezone: str | None = None
) -> list[Candidate]:
    """Extract assignment candidates from page texts.

    Args:
        pages: Plain text per page (a single entry for pasted text).
        source: Label shown to the student, such as the uploaded file name.
        timezone: The workspace's IANA zone. Deadlines the source states in
            another zone are converted to it; without it they need review.

    Raises:
        DocumentError: If the input is too long, yields too many candidates or
            ``timezone`` is not a known IANA zone.
    """
    if sum(map(len, pages)) > MAX_TEXT:
        raise DocumentError("Inputs are limited to 80,000 characters.")
    workspace = workspace_zone(timezone)
    result = []
    course = ""
    for number, page in enumerate(pages, 1):
        pending: list[str] = []
        previous = ""
        for raw in page.splitlines():
            line = raw.strip()
            if not line:
                continue
            match = COURSE_LINE.search(line)
            heading = HEADING.fullmatch(line)
            cue = DUE.search(line)
            continuation = pending and CONTINUATION.match(line)
            # A due cue inside a sentence ("Late work is due within 48 hours")
            # only starts an assignment when an absolute date follows it or a
            # relative one ("next Friday") immediately follows the cue.
            dated_cue = (
                cue
                and cue.start() > 0
                and (DATE.search(line, cue.end()) or RELATIVE.match(line, cue.end()))
            )
            starts = not continuation and (TASK.search(line) or dated_cue)
            # A new assignment or course heading closes the pending candidate.
            if pending and (starts or match or heading):
                result.append(candidate(pending, course, source, number, workspace))
                pending = []
            if match:
                course = match[0]
            elif heading:
                course = heading[1].strip()
            if starts:
                pending = [line]
            elif cue and cue.start() == 0 and not pending:
                # A bare "Due ..." line takes its title from the line above,
                # unless that line is a course heading.
                titled = previous and not (
                    COURSE_LINE.match(previous) or HEADING.fullmatch(previous)
                )
                pending = [previous, line] if titled else [line]
            elif pending:
                pending.append(line)
            previous = line
        if pending:
            result.append(candidate(pending, course, source, number, workspace))
    if len(result) > MAX_CANDIDATES:
        raise DocumentError(
            f"More than {MAX_CANDIDATES} candidates. Upload one section at a time."
        )
    return result
