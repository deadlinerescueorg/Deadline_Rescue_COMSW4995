"""Suggest a year for deadlines that the document wrote without one.

"Due Nov 29" and "Week of 12/3" give the parser a month and day but no year,
so the draft's ``due`` stays empty for the student to fill in. This module
adds a separate ``suggested_due`` beside it, never touching ``due`` or
``needs_date_review``. The student must click to use it.

The year comes from the first signal that applies:

1. **The document's term.** Fall/Autumn covers August to December in the term
   year, and January after the term is the next year. Spring is January to May
   and Summer is May to August, both in the term year. A month outside the
   term's range, or two different terms in one document, give no answer here.
2. **The nearest full date in the document**, within :data:`NEAR_DAYS` days.
   This also handles December to January rollover.
3. **The upload date**: the year that puts the date nearest to it.
4. Otherwise there is no suggestion.

The suggestion is a datetime (``YYYY-MM-DDTHH:MM``) when the time next to the
date is clear, otherwise a date (``YYYY-MM-DD``). Numeric dates are read as
month/day, and the reviewer note says so.

Spanish documents (see :mod:`intake.language`) work the same way: ``otoño
2026``, ``semestre de otoño de 2026``, ``primavera 2027`` and ``verano 2027``
name the term, ``29 de noviembre`` is a month and day, and a numeric date such
as ``7/12`` is read as day/month (and the note says so). The terms are the
northern-hemisphere ones, like the English ones.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from dateutil.parser import ParserError, parse

from .documents import Candidate
from .language import reads_day_first
from .when import (
    DATE,
    MES,
    MONTH,
    MONTH_NUMBERS_ES,
    MONTHS_PER_YEAR,
    SPANISH_DAY,
    deadline,
    read_day,
)

#: A full date elsewhere in the document counts as "nearby" this close.
NEAR_DAYS = 200
#: Months each term covers.
TERM_MONTHS = {
    "fall": range(8, 13),
    "autumn": range(8, 13),
    "spring": range(1, 6),
    "summer": range(5, 9),
}
JANUARY = 1
YEARS_AROUND = (-1, 0, 1)
MONTH_NUMBERS = {
    name: number
    for number, name in enumerate(
        [
            *("jan", "feb", "mar", "apr", "may", "jun"),
            *("jul", "aug", "sep", "oct", "nov", "dec"),
        ],
        1,
    )
}
TERM = re.compile(
    r"\b(?:(?P<a>fall|autumn|spring|summer)\s+(?:term\s+|semester\s+)?(?P<ay>20\d\d)"
    r"|(?P<by>20\d\d)\s+(?P<b>fall|autumn|spring|summer))\b",
    re.IGNORECASE,
)
#: Spanish term names ("Otoño 2026", "semestre de otoño de 2026", "2026 otoño")
#: and the English term each is read as.
TERM_ES = re.compile(
    r"\b(?:(?P<a>oto[ñn]o|primavera|verano)[ \t]{1,3}(?:del?[ \t]{1,3})?(?P<ay>20\d\d)"
    r"|(?P<by>20\d\d)[ \t]{1,3}(?:de[ \t]{1,3})?(?P<b>oto[ñn]o|primavera|verano))\b",
    re.IGNORECASE,
)
SPANISH_TERMS = {
    "otoño": "fall",
    "otono": "fall",
    "primavera": "spring",
    "verano": "summer",
}
#: A month and day with no year: "Nov 29", "Nov. 29th", "12/3" or, in Spanish,
#: "29 de noviembre".
YEARLESS = re.compile(
    rf"\b(?:(?P<name>{MONTH})\.?\s+(?P<nday>\d{{1,2}})(?:st|nd|rd|th)?"
    r"|(?P<nmonth>\d{1,2})/(?P<ndayn>\d{1,2})"
    rf"|(?P<sday>\d{{1,2}})[º°]?[ \t]{{1,3}}de[ \t]{{1,3}}(?P<sname>{MES})\.?)"
    r"(?![\d/]|,?\s+\d{4}|[ \t]{1,3}del?[ \t]{1,3}\d{4})",
    re.IGNORECASE,
)
#: A date that states its own year in a form with a known order.
FULL_DATE = re.compile(r"\d{4}-\d{2}-\d{2}|[A-Za-z]+\.?\s+\d{1,2}\D{0,4}\d{4}")
NOTE_SUGGESTED = (
    "The source gives no year. We suggest {when}, based on {basis}. "
    "Use it only if it looks right."
)
NOTE_NUMERIC = " Numeric dates were read as {order}."
ORDER_MONTH_FIRST = "month/day"
ORDER_DAY_FIRST = "day/month"
BASIS_NEARBY = "other dates in this document"
BASIS_UPLOAD = "the date you uploaded this"


def upload_date() -> date:
    """Return today's date (UTC), the upload date used as a last resort."""
    return datetime.now(UTC).date()


@dataclass(frozen=True)
class Guess:
    """A suggested year and the plain-words reason for it."""

    year: int
    basis: str


def term_of(text: str) -> tuple[str, int] | None:
    """Return the document's single ``(term, year)``, or ``None``.

    Two different terms ("Fall 2026" and "Spring 2027") are ambiguous, so none
    is chosen.
    """
    # Keyed by the canonical term, so "Autumn 2026" and "Otoño 2026" are one
    # term; the name as first written is kept for the note.
    found: dict[tuple[str, int], str] = {}
    for m in TERM.finditer(text):
        name = (m["a"] or m["b"]).lower()
        key = ("fall" if name == "autumn" else name, int(m["ay"] or m["by"]))
        found.setdefault(key, name)
    for m in TERM_ES.finditer(text):
        name = SPANISH_TERMS[(m["a"] or m["b"]).casefold()]
        found.setdefault((name, int(m["ay"] or m["by"])), name)
    if len(found) != 1:
        return None
    (_, year), name = next(iter(found.items()))
    return name, year


def valid(year: int, month: int, day: int) -> date | None:
    """Return the date, or ``None`` when it does not exist (Feb 30)."""
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _is_spanish_date(text: str, month: str) -> bool:
    """Report whether a date match is Spanish rather than an English ``29 Nov 2026``.

    It is when it has a ``de`` ("29 de nov. de 2026") or a month name that is
    not an English month ("7 dic 2026").
    """
    return re.search(r"\bde\b", text, re.IGNORECASE) is not None or (
        re.fullmatch(MONTH, month, re.IGNORECASE) is None
    )


def full_dates(text: str) -> list[date]:
    """Return every ISO or month-name date in ``text`` that states its year.

    Numeric ``1/2/2027`` dates are skipped because their order is ambiguous.
    """
    found: list[date] = []
    for match in DATE.finditer(text):
        day = SPANISH_DAY.fullmatch(match[0])
        if day and day["year"] and _is_spanish_date(match[0], day["month"]):
            # "7 de diciembre de 2026" (dateutil does not know Spanish). This
            # holds in any document: a Spanish date states its year as well.
            when = read_day(match[0], day_first=True)
            if when is not None:
                found.append(when)
            continue
        if not FULL_DATE.fullmatch(match[0]):
            continue
        try:
            found.append(parse(match[0]).date())
        except (ParserError, OverflowError):
            continue
    return found


def nearest(month: int, day: int, anchors: Sequence[date]) -> tuple[int, int] | None:
    """Return ``(days, year)`` for the year that puts the date nearest an anchor.

    ``None`` when the date exists in no nearby year, or two years tie.
    """
    scored = sorted(
        (abs((when - anchor).days), when.year)
        for anchor in anchors
        for step in YEARS_AROUND
        if (when := valid(anchor.year + step, month, day)) is not None
    )
    if not scored:
        return None
    best = scored[0]
    return None if any(s[0] == best[0] and s[1] != best[1] for s in scored) else best


def guess_year(month: int, day: int, text: str, today: date | None) -> Guess | None:
    """Pick a year for ``month``/``day`` using the rules in the module docs."""
    term = term_of(text)
    if term is not None:
        name, year = term
        label = f"the {name.title()} {year} term"
        if month in TERM_MONTHS[name]:
            return Guess(year, label)
        if name in {"fall", "autumn"} and month == JANUARY:
            return Guess(year + 1, label)
    anchors = full_dates(text)
    reach = nearest(month, day, anchors) if anchors else None
    if reach is not None and reach[0] <= NEAR_DAYS:
        return Guess(reach[1], BASIS_NEARBY)
    reach = nearest(month, day, [today]) if today is not None else None
    return Guess(reach[1], BASIS_UPLOAD) if reach is not None else None


def long_date(when: date) -> str:
    """Format ``when`` as "Nov 29, 2026"."""
    return f"{when:%b} {when.day}, {when.year}"


def suggest(
    excerpt: str, text: str, today: date | None, workspace: ZoneInfo | None
) -> tuple[str, str] | None:
    """Return ``(suggested_due, note)`` for an excerpt's one yearless date.

    Args:
        excerpt: The draft's source text. It must hold exactly one date, and
            that date must lack a year.
        text: The whole document, for its term and its other dates.
        today: The upload date, or ``None`` when unknown.
        workspace: The student's zone, used to convert a zoned time.
    """
    named = list(DATE.finditer(excerpt))
    yearless = list(YEARLESS.finditer(excerpt))
    numeric = [m for m in yearless if m["nmonth"]]
    # Exactly one date in all, and it has no year.
    if len(yearless) != 1 or len(named) + len(numeric) != 1:
        return None
    if named and re.search(r"\d{4}", named[0][0]):
        return None
    found = yearless[0]
    day_first = reads_day_first(text)
    if found["nmonth"]:
        first, second = int(found["nmonth"]), int(found["ndayn"])
        month, day = (second, first) if day_first else (first, second)
    elif found["sname"]:
        month, day = MONTH_NUMBERS_ES[found["sname"].casefold()], int(found["sday"])
    else:
        month, day = MONTH_NUMBERS[found["name"][:3].lower()], int(found["nday"])
    if not 1 <= month <= MONTHS_PER_YEAR:
        return None
    guess = guess_year(month, day, text, today)
    when = valid(guess.year, month, day) if guess else None
    if guess is None or when is None:
        return None
    full = f"{when:%B} {when.day}, {when.year}"
    swapped = f"{excerpt[: found.start()]}{full}{excerpt[found.end() :]}"
    due, _ = deadline(swapped, workspace)
    note = NOTE_SUGGESTED.format(when=long_date(when), basis=guess.basis)
    order = ORDER_DAY_FIRST if day_first else ORDER_MONTH_FIRST
    order_note = NOTE_NUMERIC.format(order=order) if found["nmonth"] else ""
    return due or when.isoformat(), note + order_note


def suggest_draft(
    draft: Candidate,
    text: str,
    today: date | None,
    workspace: ZoneInfo | None,
    focus: str | None = None,
) -> None:
    """Fill ``suggested_due`` and extend the note, in place, when one applies.

    Args:
        draft: A draft; nothing happens when it already has a ``due``.
        text: The whole document.
        today: The upload date, or ``None`` when unknown.
        workspace: The student's zone.
        focus: The text to read the date from instead of the draft's whole
            excerpt (the grounded reader's own due phrase and what follows
            it), so another date in the quote is never offered.
    """
    if draft["due"]:
        return
    result = suggest(
        draft["excerpt"] if focus is None else focus, text, today, workspace
    )
    if result is not None:
        draft["suggested_due"], note = result
        draft["note"] = f"{draft['note']} {note}".strip()


def add_suggestions(
    drafts: Iterable[Candidate],
    pages: Iterable[str],
    today: date | None,
    workspace: ZoneInfo | None,
) -> None:
    """Run :func:`suggest_draft` on each draft, reading its whole excerpt.

    ``due`` and ``needs_date_review`` are never changed. Drafts that already
    have a deadline keep ``suggested_due`` empty.
    """
    text = "\n".join(pages)
    for draft in drafts:
        suggest_draft(draft, text, today, workspace)
