"""Offline, evidence-preserving extraction. Candidate fields are always editable."""

import re
from io import BytesIO
from uuid import uuid4

from dateutil.parser import parse
from pypdf import PdfReader

MAX_TEXT = 80_000
COURSE = re.compile(r"\b[A-Z]{2,6}\s*[A-Z]?\d{3,4}[A-Z]?\b")
TASK = re.compile(
    r"\b(?:problem set|assignment|homework|lab|essay|report|project|quiz|exam|draft|worksheet|presentation|reflection|paper|pset|hw)\b",
    re.I,
)
DUE = re.compile(
    r"\b(?:due(?:\s+(?:date|by|on))?|deadline|submit\s+by|hand\s+in\s+by)\b\s*[:–-]?\s*",
    re.I,
)
MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE = re.compile(
    rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}|{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?)(?![\dA-SU-Z])",
    re.I,
)
CLOCK = re.compile(
    r"^\s*(?:[,T]|at)?\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2})(?!\w)", re.I
)


def pdf_pages(data):
    if not data.startswith(b"%PDF-"):
        raise ValueError("Choose a selectable-text PDF.")
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted or len(reader.pages) > 50:
            raise ValueError("Use an unlocked PDF with at most 50 pages.")
        pages = []
        size = 0
        for page in reader.pages:
            content = page.extract_text() or ""
            size += len(content)
            if size > MAX_TEXT:
                raise ValueError("Use a shorter PDF or paste the relevant section.")
            pages.append(content)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("The PDF could not be read. Try pasting its text.") from exc
    if not any(p.strip() for p in pages):
        raise ValueError(
            "No selectable text was found. Paste the assignment instructions."
        )
    return pages


def candidate(lines, course, source, page):
    excerpt = "\n".join(lines)
    due = DUE.search(excerpt)
    tail = excerpt[due.end() :] if due else excerpt
    dates = list(DATE.finditer(tail))
    deadline = ""
    note = "Enter the full deadline, including its local time."
    if len(dates) == 1:
        date = dates[0]
        clock = CLOCK.match(tail[date.end() :])
        zone_suffix = tail[date.end() + clock.end() :].lstrip() if clock else ""
        if re.match(
            r"(?:UTC|GMT|[ECMP][DS]?T|Z)\b|[+-]\d{2}:?\d{2}", zone_suffix, re.I
        ):
            note = "Source specifies a time zone. Convert to the workspace time zone before confirming."
        elif "/" in date[0] and all(int(n) <= 12 for n in date[0].split("/")[:2]):
            note = "Numeric date order is ambiguous. Check the source before choosing a deadline."
        elif clock and re.search(r"\d{4}", date[0]):
            try:
                deadline = parse(date[0] + " " + clock[1]).isoformat(timespec="minutes")
                note = "Verify the deadline in the selected time zone."
            except ValueError:
                pass
    elif len(dates) > 1:
        note = "Multiple dates found. Check the source before choosing a deadline."
    title = DUE.split(lines[0], maxsplit=1)[0]
    title = COURSE.sub("", title).strip(" #•|:–—-\t")
    return dict(
        id=str(uuid4()),
        title=title[:200],
        course=course,
        due=deadline,
        minutes=None,
        priority="normal",
        source=source,
        page=page,
        excerpt=excerpt,
        note=note,
    )


def extract(pages, source):
    if sum(map(len, pages)) > MAX_TEXT:
        raise ValueError("Inputs are limited to 80,000 characters.")
    result = []
    course = ""
    for number, page in enumerate(pages, 1):
        pending = []
        previous = ""
        for raw in page.splitlines():
            line = raw.strip()
            if not line:
                continue
            match = COURSE.search(line)
            heading = re.fullmatch(r"Course:\s*(.+)", line, re.I)
            cue = DUE.search(line)
            # Imperative instructions such as "Submit your report online" belong
            # to the preceding assignment, even when they repeat its name.
            continuation = pending and re.match(
                r"^(?:submit|upload|bring|include|write|read|complete|your|the|this)\b",
                line,
                re.I,
            )
            starts = not continuation and (
                TASK.search(line) or (cue and cue.start() > 0)
            )
            if pending and (starts or match or heading):
                result.append(candidate(pending, course, source, number))
                pending = []
            if match or heading:
                course = match[0] if match else heading[1].strip()
            if starts:
                pending = [line]
            elif cue and not pending:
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
    if len(result) > 100:
        raise ValueError("More than 100 candidates. Upload one section at a time.")
    return result
