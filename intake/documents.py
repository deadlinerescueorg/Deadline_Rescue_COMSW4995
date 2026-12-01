"""Offline, evidence-preserving extraction. Candidate fields are always editable.

:func:`extract` scans plain-text pages line by line, groups lines into
assignment candidates, and keeps the original excerpt next to every draft so
the student can verify it. A deadline is only pre-filled when the source names
exactly one unambiguous date with a year and a local time; otherwise ``due`` is
empty and ``note`` explains what the student must check.
"""

import re
from collections.abc import Sequence
from io import BytesIO
from uuid import uuid4

from dateutil.parser import parse
from pypdf import PdfReader

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

MAX_TEXT = 80_000
MAX_PAGES = 50
MAX_CANDIDATES = 100
MAX_TITLE = 200
COURSE = re.compile(r"\b[A-Z]{2,6}\s*[A-Z]{0,2}\d{3,4}[A-Z]?\b")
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
CLOCK = re.compile(
    r"^\s*(?:[,T]|at)?\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2})(?!\w)",
    re.IGNORECASE,
)
ZONE_SUFFIX = re.compile(
    r"(?:UTC|GMT|[ECMP][DS]?T|Z)\b|[+-]\d{2}:?\d{2}", re.IGNORECASE
)
HEADING = re.compile(r"Course:\s*(.+)", re.IGNORECASE)
# Imperative instructions such as "Submit your report online" belong to the
# preceding assignment, even when they repeat its name.
CONTINUATION = re.compile(
    r"^(?:submit|upload|bring|include|write|read|complete|your|the|this)\b",
    re.IGNORECASE,
)


MONTHS_PER_YEAR = 12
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
NOTE_VERIFY = "Verify the deadline in the selected time zone."


class DocumentError(ValueError):
    """A document problem whose message can be shown to the student."""


class Candidate(TypedDict):
    """Draft assignment awaiting student review.

    ``due`` is a naive local ISO datetime (``YYYY-MM-DDTHH:MM``) or ``""`` when
    the student must supply it. ``minutes`` is always ``None`` until the
    student estimates the remaining effort.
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

    Raises:
        DocumentError: If the bytes are not a readable, unlocked, text-bearing
            PDF within the page and text limits.
    """
    if not data.startswith(b"%PDF-"):
        raise DocumentError("Choose a selectable-text PDF.")
    try:
        pages = _extract_pages(PdfReader(BytesIO(data)))
    except DocumentError:
        raise
    except Exception as exc:
        # pypdf failures (including its ValueErrors) are not student-friendly.
        raise DocumentError("The PDF could not be read. Try pasting its text.") from exc
    if not any(p.strip() for p in pages):
        raise DocumentError(
            "No selectable text was found. Paste the assignment instructions."
        )
    return pages


def _extract_pages(reader: PdfReader) -> list[str]:
    """Extract page text within the page and text limits.

    Raises:
        DocumentError: If the PDF is locked, too long, or has too much text.
    """
    if reader.is_encrypted or len(reader.pages) > MAX_PAGES:
        raise DocumentError(f"Use an unlocked PDF with at most {MAX_PAGES} pages.")
    pages = []
    size = 0
    for page in reader.pages:
        content = page.extract_text() or ""
        size += len(content)
        if size > MAX_TEXT:
            raise DocumentError("Use a shorter PDF or paste the relevant section.")
        pages.append(content)
    return pages


def deadline(tail: str) -> tuple[str, str]:
    """Infer a local deadline from the text that follows a due cue.

    Returns:
        ``(due, note)`` where ``due`` is ``""`` unless exactly one dated,
        timed, unambiguous deadline is present.
    """
    dates = list(DATE.finditer(tail))
    if len(dates) != 1:
        return "", NOTE_MULTIPLE if dates else NOTE_MISSING
    found = dates[0]
    clock = CLOCK.match(tail[found.end() :])
    zone_suffix = tail[found.end() + clock.end() :].lstrip() if clock else ""
    numeric = found[0].split("/")[:2] if "/" in found[0] else []
    note = NOTE_MISSING
    if ZONE_SUFFIX.match(zone_suffix):
        note = NOTE_ZONED
    elif numeric and all(int(n) <= MONTHS_PER_YEAR for n in numeric):
        # 01/02/2027 could be January 2 or February 1.
        note = NOTE_AMBIGUOUS
    elif clock and re.search(r"\d{4}", found[0]):
        try:
            due = parse(found[0] + " " + clock[1]).isoformat(timespec="minutes")
        except ValueError:
            pass
        else:
            return due, NOTE_VERIFY
    return "", note


def candidate(lines: list[str], course: str, source: str, page: int) -> Candidate:
    """Build a reviewable candidate from the lines describing one assignment."""
    excerpt = "\n".join(lines)
    due = DUE.search(excerpt)
    when, note = deadline(excerpt[due.end() :] if due else excerpt)
    title = DUE.split(lines[0], maxsplit=1)[0]
    title = COURSE.sub("", title).strip(" #•|:–—-\t")
    return {
        "id": str(uuid4()),
        "title": title[:MAX_TITLE],
        "course": course,
        "due": when,
        "minutes": None,
        "priority": "normal",
        "source": source,
        "page": page,
        "excerpt": excerpt,
        "note": note,
        "needs_date_review": not bool(when),
    }


def extract(pages: Sequence[str], source: str) -> list[Candidate]:
    """Extract assignment candidates from page texts.

    Args:
        pages: Plain text per page (a single entry for pasted text).
        source: Label shown to the student, such as the uploaded file name.

    Raises:
        DocumentError: If the input is too long or yields too many candidates.
    """
    if sum(map(len, pages)) > MAX_TEXT:
        raise DocumentError("Inputs are limited to 80,000 characters.")
    result = []
    course = ""
    for number, page in enumerate(pages, 1):
        pending: list[str] = []
        previous = ""
        for raw in page.splitlines():
            line = raw.strip()
            if not line:
                continue
            match = COURSE.search(line)
            heading = HEADING.fullmatch(line)
            cue = DUE.search(line)
            continuation = pending and CONTINUATION.match(line)
            starts = not continuation and (
                TASK.search(line) or (cue and cue.start() > 0)
            )
            # A new assignment or course heading closes the pending candidate.
            if pending and (starts or match or heading):
                result.append(candidate(pending, course, source, number))
                pending = []
            if match:
                course = match[0]
            elif heading:
                course = heading[1].strip()
            if starts:
                pending = [line]
            elif cue and not pending:
                # A bare "Due ..." line takes its title from the line above.
                pending = (
                    [previous, line]
                    if previous and not COURSE.fullmatch(previous)
                    else [line]
                )
            elif pending:
                pending.append(line)
            previous = line
        if pending:
            result.append(candidate(pending, course, source, number))
    if len(result) > MAX_CANDIDATES:
        raise DocumentError(
            f"More than {MAX_CANDIDATES} candidates. Upload one section at a time."
        )
    return result
