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

Real syllabi add layouts the templated inputs lack, handled by :class:`Scanner`
and :mod:`intake.layout`: Markdown markup around titles and course headings;
schedule tables with one assignment per row (the title is the cell that names
the work, and a row's date cell combines with a ``due 11:59 pm`` note in the
same row); tables whose header names a work and a date column; a lone ``Due``
line that names the work on the next line; and lines that mention an
assignment without assigning one (cancelled rows, exam review sessions, policy
sentences with ``must`` or ``no``). Ambiguity still leaves ``due`` blank.
"""

import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from io import BytesIO
from typing import NamedTuple, NotRequired
from uuid import uuid4
from zoneinfo import ZoneInfo

from dateutil.parser import parse
from pypdf import PdfReader

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

from .calendars import CalendarError, zone
from .layout import Table, cells, header, is_separator, plain, row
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
# All-caps layout words ("FALL 2026", "TOTAL 100%", "ROOM 1012", "PAGE 1234")
# have the same shape, so they are refused as the department prefix.
NOT_A_DEPARTMENT = (
    "FALL|SPRING|SUMMER|WINTER|TERM|YEAR|JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP"
    "|SEPT|OCT|NOV|DEC|JUNE|JULY|MARCH|APRIL|AUGUST|TOTAL|ROOM|PAGE|WEEK|UNIT"
    "|DAY|GRADE|SCORE|POINTS|CLASS|LEVEL|TABLE|FIGURE|ITEM|STEP|PART"
)
COURSE = re.compile(
    rf"\b(?!(?:{NOT_A_DEPARTMENT})(?![A-Z]))[A-Z]{{2,6}}\s{{0,3}}[A-Z]{{0,2}}\d{{3,4}}[A-Z]?\b"
)
COURSE_LINE = re.compile(rf"^{COURSE.pattern}")
TASK = re.compile(
    r"\b(?:problem set|assignment|homework|lab|essay|report|project|quiz|exam"
    r"|draft|worksheet|presentation|reflection|paper|midterm|pset|hw)\d*\b",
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
HEADING = re.compile(r"Course:\s*(.+)", re.IGNORECASE)
LEAD_HASH = re.compile(r"#{1,6}\s")
# A line that is only a due cue ("Due"): the work is named on the next line.
BARE_DUE = re.compile(r"(?:due|deadline)s?\s*[:–-]?", re.IGNORECASE)
# Exam review sessions and cancelled meetings are not assignments. "Peer
# review" and "critical review" are, so review needs an exam word before it.
REVIEW = re.compile(
    r"\b(?:exam|midterm|quiz|test|final)\b[^.|]{0,12}\breview\b"
    r"|\breview\s+sessions?\b",
    re.IGNORECASE,
)
CANCELLED = re.compile(r"\bcancell?ed\b", re.IGNORECASE)
# Registrar deadlines ("add deadline", "last day to drop") are not coursework,
# even beside a date.
ADMIN = re.compile(
    r"\b(?:add|drop|withdraw(?:al)?|registration)\b[^.|]{0,20}"
    r"\bdeadline\b",
    re.IGNORECASE,
)
# "by 1:00 PM that lab day" and "on the following lab day" repeat every week
# and name no single assignment.
RECURRING = re.compile(
    r"\b(?:that|the\s+same|the\s+following|each)\s+(?:lab\s+|class\s+|lecture\s+)?day\b",
    re.IGNORECASE,
)
# A clock time at the start of a line: "11:59pm", "5 PM", "17:00", "noon".
WHEN = re.compile(r"\d{1,2}:\d{2}|\d{1,2}\s?[ap]\.?m\b|noon", re.IGNORECASE)
# Verbs that make the start of a line a descriptive sentence ("Problem sets are
# programming assignments", "Entries can be revised") rather than a name.
DESCRIBING = frozenset({"are", "can", "will", "may"})
# A leading size requirement ("2,000-2,500 words") is not an assignment name.
LENGTH_UNITS = frozenset({"word", "words", "page", "pages", "slide", "slides"})
# Rules and negations ("must", "there will be", "no final exam") describe
# policy rather than name an assignment.
POLICY = re.compile(
    r"\b(?:must|shall|should|cannot|can't|won't|never|not|required)\b"
    r"|\bno\b(?!\.)"
    r"|\b(?:there|you|your|each|every|students?)\b.*\b(?:will|can|may)\b",
    re.IGNORECASE,
)
# An assignment noun must be among the first words of a line, or the line has
# a dated due cue, to start a candidate.
EARLY_WORDS = 4
# Characters trimmed from both ends of a title.
JUNK = " #•|:–—-\t(*["
LIST_NUMBER = re.compile(r"^\d+[.)]\s+")
# A sentence ends at a period after a word of three or more letters, so "no."
# and "Dr." do not end a title.
SENTENCE = re.compile(r"(?<=[A-Za-z]{3})[.?!]\s+(?=[A-Z])")
# A label that ends in a number is the whole title when six or more words of
# description follow its colon, or three or more that end in a full stop: a
# long description or an instruction is not part of the name.
LABEL_END = re.compile(r"\d[A-Za-z]?$")
MIN_DESCRIPTION_WORDS = 6
MIN_INSTRUCTION_WORDS = 3
# A title stops where its date starts, and loses a trailing verb or preposition
# ("Homework 4 is", "Midterm on").
TRAILING = frozenset({"is", "are", "was", "were", "will", "be", "on", "at", "by"})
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
NOTE_SHORT_YEAR = (
    "The date has a two-digit year. Enter the full deadline with a four-digit year."
)
NOTE_TRUNCATED = (
    f"Only the first {MAX_CANDIDATES} assignments were drafted. "
    "Upload the rest as a separate section."
)
NOTE_VERIFY = "Verify the deadline in the selected time zone."
NOTE_EFFORT = "Effort estimate taken from the source. Check it before confirming."
TOO_LONG = "Inputs are limited to 80,000 characters."
# Which reader produced a draft: this module's rules, or the grounded model
# path in :mod:`intake.assisted`.
BUILT_IN = "built-in"


class Origin(NamedTuple):
    """Where a candidate was found: its course, source label and page."""

    course: str
    source: str
    page: int


class DocumentError(ValueError):
    """A document problem whose message can be shown to the student."""


class Candidate(TypedDict):
    """Draft assignment awaiting student review.

    ``due`` is a naive local ISO datetime (``YYYY-MM-DDTHH:MM``) or ``""`` when
    the student must supply it. ``minutes`` is ``None`` unless the source states
    an effort estimate (see :func:`effort`); the student can always change it.
    ``reader`` is ``"built-in"`` for these rules and ``"assistant"`` for a
    draft read by the student's model (see :mod:`intake.assisted`).
    ``document`` is added by the API after parsing: the id of the staged
    document the draft came from (see :mod:`intake.library`).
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
    reader: str
    document: NotRequired[str]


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


def title_of(lines: list[str]) -> str:
    """Name the assignment described by ``lines``.

    The title is the text before the due cue, without Markdown markup, a list
    number, a trailing open bracket or anything after the first sentence. In a
    table row it is the cell that names the work. A label ending in a number
    keeps only the label when a long description follows its colon
    (``Homework 1: Read the syllabus and ...``).
    """
    first = next((ln for ln in lines if not BARE_DUE.fullmatch(plain(ln))), lines[0])
    fields = row(first)
    if fields:
        # The cell with the due cue names the work; failing that, the first
        # cell with an assignment noun.
        first = next(
            (c for c in fields if DUE.search(c) and TASK.search(c)),
            next((c for c in fields if TASK.search(c) and not REVIEW.search(c)), first),
        )
    title = DUE.split(plain(first), maxsplit=1)[0]
    dated = DATE.search(title)
    if dated and dated.start() > 0:
        title = title[: dated.start()]
    title = COURSE_LINE.sub("", title).strip(JUNK)
    title = LIST_NUMBER.sub("", title)
    label = numbered_label(title)
    title = label or SENTENCE.split(title, maxsplit=1)[0]
    words = title.strip(JUNK).split()
    while words and words[-1].lower() in TRAILING:
        words.pop()
    return " ".join(words).strip(JUNK)


def numbered_label(title: str) -> str:
    """Return ``Homework 1`` from ``Homework 1: Read the syllabus and ...``.

    The label must end in a number and a long description (six or more words)
    or a sentence of three or more words must follow the colon; otherwise
    ``""`` (a short subtitle such as ``Project 2: Linked Lists`` is part of the
    name). Scanning one colon at a time keeps this linear in the title length.
    """
    label, colon, description = title.partition(":")
    ends_in_number = LABEL_END.search(label.rstrip())
    words = len(description.split())
    sentence = words >= MIN_INSTRUCTION_WORDS and description.rstrip().endswith(
        (".", "?")
    )
    long = words >= MIN_DESCRIPTION_WORDS or sentence
    return label.strip() if colon and ends_in_number and long else ""


def shared_date(line: str, workspace: ZoneInfo | None) -> tuple[str, str] | None:
    """Combine a table row's date cell with a ``due 11:59 pm`` note in the row.

    ``| 9 | Feb 3 2025 | Circuits | Homework 1 due 11:59 pm`` states the date in
    one cell and the time after the cue. Prose is never combined this way,
    since a date earlier in a sentence usually belongs to something else.

    Returns:
        The :func:`deadline` result, or ``None`` when ``line`` is not a row
        with a cue, exactly one date before it and none after it.
    """
    cue = DUE.search(line)
    if not cue or not row(line):
        return None
    dates = list(DATE.finditer(line[: cue.start()]))
    tail = line[cue.end() :]
    if len(dates) != 1 or DATE.search(tail):
        return None
    return deadline(f"{dates[0][0]} {tail}", workspace)


def build(
    title: str,
    excerpt: str,
    deadline_result: tuple[str, str],
    origin: Origin,
) -> Candidate:
    """Assemble a candidate from its parts; effort comes from the excerpt."""
    when, note = deadline_result
    minutes = effort(excerpt)
    if minutes is not None:
        note = f"{note} {NOTE_EFFORT}"
    return {
        "id": str(uuid4()),
        "title": title[:MAX_TITLE],
        "course": origin.course,
        "due": when,
        "minutes": minutes,
        "priority": "normal",
        "source": origin.source,
        "page": origin.page,
        "excerpt": excerpt,
        "note": note,
        "needs_date_review": not bool(when),
        "reader": BUILT_IN,
    }


def is_heading(lines: list[str]) -> bool:
    """Return whether ``lines`` is a bare section heading such as ``Final Project``.

    A heading has no number, no due cue and no later line that opens with a due
    cue, a date or a clock time (``Final Project`` followed by ``Due Friday`` or
    ``(11:59pm)`` is an assignment). The student would have nothing to check
    against the document, and a heading is far more often a section title than
    the name of one assignment.
    """
    first = plain(lines[0])
    if any(ch.isdigit() for ch in first) or DUE.search(first):
        return False
    return not any(opens_with_when(plain(rest)) for rest in lines[1:])


def opens_with_when(text: str) -> bool:
    """Return whether a line opens with a due cue, a date or a clock time."""
    lead = text.lstrip("(@[ ")
    cue = DUE.match(lead)
    return bool(cue or DATE.match(lead) or WHEN.match(lead) or RELATIVE.match(lead))


def candidate(
    lines: list[str], origin: Origin, workspace: ZoneInfo | None = None
) -> Candidate | None:
    """Build a reviewable candidate from the lines describing one assignment.

    Returns:
        The candidate, or ``None`` when its first line says it was cancelled.
    """
    if CANCELLED.search(lines[0]):
        return None
    excerpt = "\n".join(lines)
    if is_heading(lines) or (RECURRING.search(lines[0]) and not DATE.search(excerpt)):
        return None
    due = DUE.search(excerpt)
    result = shared_date(lines[0], workspace)
    if result is None:
        result = deadline(excerpt[due.end() :] if due else excerpt, workspace)
    return build(title_of(lines), excerpt, result, origin)


def table_candidates(
    row_cells: list[str],
    line: str,
    table: Table,
    origin: Origin,
    workspace: ZoneInfo | None,
) -> list[Candidate]:
    """Read one assignment per ``;``-separated title in a table row.

    The deadline comes from the row's date cell only, so the other cells (a
    topic, a room, a second date) cannot change it. A row with an empty work
    cell lists no assignment.
    """
    if max(table.work, table.date) >= len(row_cells):
        return []
    work = row_cells[table.work]
    if CANCELLED.search(work) or REVIEW.search(work):
        return []
    names = [n.strip(JUNK) for n in plain(work).split(";")]
    names = [n for n in names if not ADMIN.search(n)]
    result = deadline(row_cells[table.date], workspace)
    cue = DUE.search(work)
    if not result[0] and cue and not DATE.search(work[cue.end() :]):
        # "Homework 1 due 11:59 pm" under a Date column supplies the time.
        result = deadline(f"{row_cells[table.date]} {work[cue.end() :]}", workspace)
    return [build(name, line, result, origin) for name in names if name]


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


class Scanner:
    """Group the lines of a document into assignment candidates.

    Feed lines with :meth:`feed`, then call :meth:`finish` at the end of each
    page. The scanner remembers the current course across pages.
    """

    def __init__(self, source: str, workspace: ZoneInfo | None) -> None:
        """Start with no course, no pending lines and no table."""
        self.source = source
        self.workspace = workspace
        self.result: list[Candidate] = []
        self.course = ""
        self.page = 1
        self.pending: list[str] = []
        self.previous = ""
        # The line before ``previous``, for a name above a length requirement.
        self.earlier = ""
        self.table: Table | None = None
        # A bare "Due" line was just seen; the next line names the work.
        self.lead = ""
        # The previous line was a course heading, so it cannot title a "Due".
        self.heading = False

    def origin(self) -> Origin:
        """Return where the current line is: course, source label and page."""
        return Origin(self.course, self.source, self.page)

    def close(self) -> None:
        """Turn the pending lines into a candidate."""
        if self.pending:
            found = candidate(self.pending, self.origin(), self.workspace)
            if found:
                self.result.append(found)
        self.pending = []

    def finish(self) -> None:
        """Close the last candidate of a page and forget its table."""
        self.close()
        self.table = None
        self.lead = ""
        self.previous = ""
        self.earlier = ""
        self.heading = False

    @staticmethod
    def course_of(line: str, text: str, opens_assignment: bool) -> str | None:
        """Return the course a line names, or ``None`` if it is not a heading.

        A line that opens with a course code names it. So does ``Course: ...``
        (the code alone when one follows) and a Markdown heading containing a
        code after an institution prefix (``# UBC CPSC 330: Machine Learning``).
        ``opens_assignment`` says the line starts an assignment, so a code
        buried in a Markdown heading is part of its title, not a course.
        """
        match = COURSE_LINE.search(text)
        heading = HEADING.fullmatch(text)
        if match:
            return match[0]
        if heading:
            named = COURSE_LINE.match(heading[1])
            return named[0] if named else heading[1].strip()
        found = (
            None
            if opens_assignment or not LEAD_HASH.match(line.lstrip())
            else COURSE.search(text)
        )
        return found[0] if found else None

    def table_row(self, line: str, text: str) -> bool:
        """Consume ``line`` if it is a row of the current table or its header."""
        if self.table is None:
            header_table = header(text)
            if header_table:
                self.close()
                self.table = header_table
                return True
            return False
        if is_separator(text):
            return True
        parsed = cells(text, self.table)
        if parsed is None:
            self.table = None
            return False
        self.result.extend(
            table_candidates(parsed, line, self.table, self.origin(), self.workspace)
        )
        return True

    def feed(self, raw: str) -> None:
        """Process one line of the page."""
        line = raw.strip()
        if not line:
            return
        text = plain(line)
        if self.table_row(line, text):
            return
        cue = DUE.search(text)
        continuation = self.pending and CONTINUATION.match(text)
        # A due cue inside a sentence ("Late work is due within 48 hours") only
        # starts an assignment when an absolute date follows it or a relative
        # one ("next Friday") immediately follows the cue.
        dated_cue = bool(
            cue
            and cue.start() > 0
            and (DATE.search(text, cue.end()) or RELATIVE.match(text, cue.end()))
        )
        review = bool(ADMIN.search(text)) or (
            bool(REVIEW.search(text)) and not dated_cue
        )
        starts = not continuation and not review and names_work(text, dated_cue)
        # A new assignment, review session or course heading closes the pending
        # candidate.
        named = self.course_of(line, text, starts)
        is_course = named is not None
        if self.pending and (starts or review or is_course):
            self.close()
        if named is not None:
            self.course = named
        bare = BARE_DUE.fullmatch(text)
        if starts:
            self.pending = [self.lead, line] if self.lead else [line]
        elif bare and not self.pending:
            # A lone "Due" names the work on the next line, not the line above.
            self.lead = line
            self.earlier = ""
            self.previous = line
            self.heading = False
            return
        elif (
            cue and cue.start() == 0 and not self.pending and states_deadline(text, cue)
        ):
            # A "Due ..." line takes its title from the line above, unless that
            # line is a course heading.
            titled = self.previous and not self.heading
            if titled and is_length_line(self.previous):
                # "2,000 words" is a requirement: the name is the line above it.
                self.pending = (
                    [self.earlier, self.previous, line] if self.earlier else [line]
                )
            else:
                self.pending = [self.previous, line] if titled else [line]
        elif self.lead and not is_course and not review:
            self.pending = [self.lead, line]
        elif self.pending and not review:
            self.pending.append(line)
        self.lead = ""
        self.earlier = "" if self.heading else self.previous
        self.previous = line
        self.heading = is_course


def is_length_line(line: str) -> bool:
    """Return whether ``line`` opens with a size requirement like ``2,000 words``.

    Reads the leading number and its unit without a backtracking pattern.
    """
    text = plain(line)
    rest = text.lstrip("0123456789,.-–— ")
    if rest == text or not text[:1].isdigit():
        return False
    unit = rest.split(maxsplit=1)[0].strip(",.;:").lower() if rest else ""
    return unit in LENGTH_UNITS


def is_sentence(text: str, dated_cue: bool) -> bool:
    """Return whether ``text`` starts with a descriptive sentence, not a name.

    ``Problem sets are programming assignments`` and ``Entries can be revised
    ...`` have a verb such as ``are``, ``can``, ``will`` or ``may`` before any
    due cue, and no date that would make them a dated statement
    (``Quizzes will be held on Oct 5``). A trailing ``is``, ``will be`` or ``on``
    belongs to a title like ``Homework 4 is due`` and does not count. A dated
    due cue in the first sentence (``Essay 2 will be graded, due Oct 5``) keeps
    the line an assignment.
    """
    # A verb after a colon belongs to a subtitle ("Essay 2: What are rights?").
    first = SENTENCE.split(text, maxsplit=1)[0].split(":", maxsplit=1)[0]
    cue = DUE.search(first)
    if cue and dated_cue:
        return False
    head = first[: cue.start()] if cue else first
    if DATE.search(head):
        return False
    words = head.split()
    while words and words[-1].lower().strip(JUNK) in TRAILING:
        words.pop()
    return any(word.lower().strip(JUNK) in DESCRIBING for word in words)


def states_deadline(text: str, cue: re.Match[str]) -> bool:
    """Return whether a line opening with a due cue gives a date or time.

    ``Due Nov 3`` and ``Due 5 PM Friday`` extend the line above; a sentence such
    as ``Due dates will be listed in Canvas`` does not.
    """
    rest = text[cue.end() :]
    return bool(DATE.search(rest) or CLOCK.match(rest) or RELATIVE.match(rest))


def names_work(text: str, dated_cue: bool) -> bool:
    """Return whether ``text`` looks like the name of an assignment.

    A dated due cue is enough, and a table row qualifies when one of its cells
    does. Otherwise the line needs an assignment noun in
    its first few words and no rule or negation (``must``, ``no``, ``there
    will``), so policy prose such as "To turn in each lab, run ..." or "There
    is no final exam" is not drafted.
    """
    fields = row(text)
    if not fields and is_sentence(text, dated_cue):
        return False
    if dated_cue:
        return True
    if fields:
        return any(names_work(cell, dated_cue) for cell in fields)
    task = TASK.search(text)
    if not task or POLICY.search(text):
        return False
    return len(text[: task.start()].split()) < EARLY_WORDS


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
        DocumentError: If the input is too long or
            ``timezone`` is not a known IANA zone.
    """
    if sum(map(len, pages)) > MAX_TEXT:
        raise DocumentError(TOO_LONG)
    scanner = Scanner(source, workspace_zone(timezone))
    for number, page in enumerate(pages, 1):
        scanner.page = number
        for raw in page.splitlines():
            scanner.feed(raw)
        scanner.finish()
    found = scanner.result
    if len(found) > MAX_CANDIDATES:
        # Keep the first page of work and tell the student, on the notes that
        # the review screen already shows, that the rest was left out.
        found = found[:MAX_CANDIDATES]
        for edge in (found[0], found[-1]):
            edge["note"] = f"{edge['note']} {NOTE_TRUNCATED}".strip()
    return found
