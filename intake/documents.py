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

Spanish syllabi use the same rules with Spanish words: due cues (``fecha
límite``, ``entrega``, ``se entrega``, ``vence``), assignment nouns (``tarea``,
``examen``, ``parcial``, ``proyecto``, ``laboratorio``, ``prueba``), course
headings (``Curso:``) and table headers, with the dates and times of
:mod:`intake.when`. :func:`extract` decides the document's language once
(:func:`intake.language.reads_day_first`); in a Spanish document a numeric date such
as ``07/12/2026`` is read day-first and the note says so, and in any other
document it is read exactly as before.
"""

import re
from collections.abc import Sequence
from typing import NamedTuple, NotRequired
from uuid import uuid4
from zoneinfo import ZoneInfo

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

from .calendars import CalendarError, zone
from .language import reads_day_first
from .layout import Table, cells, header, is_separator, plain, row
from .pdf import (
    MAX_CONTENT,
    MAX_PAGE_CONTENT,
    MAX_PAGES,
    MAX_TEXT,
    PDF_TIMED_OUT,
    PDF_UNREADABLE,
    TIME_LIMIT_SECONDS,
    DocumentError,
    pdf_pages,
    read_pdf,
)
from .when import (
    CLOCK,
    DATE,
    MINUTES_PER_HOUR,
    NOTE_AMBIGUOUS,
    NOTE_MERIDIEM,
    NOTE_MIDNIGHT,
    NOTE_MISSING,
    NOTE_MULTIPLE,
    NOTE_SHORT_YEAR,
    NOTE_VERIFY,
    NOTE_ZONED,
    RELATIVE,
    WEEKDAY_ES,
    ZONE_SUFFIX,
    convert,
    deadline,
    source_zone,
)

# Names other modules and tests import from here; they now live in
# :mod:`intake.pdf` and :mod:`intake.when`.
__all__ = [
    "DATE",
    "MAX_CONTENT",
    "MAX_PAGES",
    "MAX_PAGE_CONTENT",
    "MAX_TEXT",
    "NOTE_AMBIGUOUS",
    "NOTE_MERIDIEM",
    "NOTE_MIDNIGHT",
    "NOTE_MISSING",
    "NOTE_MULTIPLE",
    "NOTE_SHORT_YEAR",
    "NOTE_VERIFY",
    "NOTE_ZONED",
    "PDF_TIMED_OUT",
    "PDF_UNREADABLE",
    "TIME_LIMIT_SECONDS",
    "ZONE_SUFFIX",
    "DocumentError",
    "convert",
    "deadline",
    "pdf_pages",
    "read_pdf",
    "source_zone",
]

# The confirm endpoint accepts at most two weeks of effort per task.
MAX_EFFORT_MINUTES = 20_160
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
    # Spanish layout words ("CURSO 2026", "AULA 1012", "TEMA 1234").
    "|CURSO|AULA|SALA|TEMA|GRUPO|CLASE|SEMANA|SESION|PAGINA|NOTA"
)
COURSE = re.compile(
    rf"\b(?!(?:{NOT_A_DEPARTMENT})(?![A-Z]))[A-Z]{{2,6}}\s{{0,3}}[A-Z]{{0,2}}\d{{3,4}}[A-Z]?\b"
)
COURSE_LINE = re.compile(rf"^{COURSE.pattern}")
TASK = re.compile(
    r"\b(?:problem set|assignment|homework|lab|essay|report|project|quiz|exam"
    r"|draft|worksheet|presentation|reflection|paper|midterm|pset|hw"
    # Spanish: "Entrega 3" names work (see DUE), "trabajo" only with a kind.
    r"|tareas?|laboratorios?|pr[aá]cticas?|proyectos?|ensayos?|informes?"
    r"|reportes?|presentaci[oó]n|presentaciones|ex[aá]men(?:es)?|parcial(?:es)?"
    r"|pruebas?|cuestionarios?|talleres|taller|entrega[ \t]{1,3}\d+"
    r"|trabajos?[ \t]{1,3}(?:pr[aá]cticos?|final(?:es)?|en[ \t]{1,3}grupo|grupal))"
    r"\d*\b",
    re.IGNORECASE,
)
# "entrega" is a cue unless it names the work ("Entrega 3:", "Entrega 3 –").
DUE = re.compile(
    r"\b(?:due(?:\s+(?:date|by|on))?|deadline|submit\s+by|hand\s+in\s+by"
    r"|fecha[ \t]{1,3}(?:l[ií]mite|de[ \t]{1,3}entrega|tope)"
    r"|(?:se[ \t]{1,3})?entrega(?![ \t]{1,3}\d{1,2}"
    r"(?:[ \t]{0,3}[:.)–-]|[ \t]{0,3}$|[ \t]{1,3}(?:el|para|hasta|antes)\b))"
    r"(?:[ \t]{1,3}(?:para[ \t]{1,3})?el)?"
    r"|vence|vencen|vencimiento|plazo[ \t]{1,3}de[ \t]{1,3}entrega)\b"
    r"\s*[:–-]?\s*",
    re.IGNORECASE,
)
HEADING = re.compile(r"(?:Course|Curso|Asignatura|Materia):\s*(.+)", re.IGNORECASE)
LEAD_HASH = re.compile(r"#{1,6}\s")
# A line that is only a due cue ("Due"): the work is named on the next line.
BARE_DUE = re.compile(
    r"(?:due|deadline|entrega|fecha[ \t]{1,3}l[ií]mite|vence)s?\s*[:–-]?",
    re.IGNORECASE,
)
# Exam review sessions and cancelled meetings are not assignments. "Peer
# review" and "critical review" are, so review needs an exam word before it.
REVIEW = re.compile(
    r"\b(?:exam|midterm|quiz|test|final)\b[^.|]{0,12}\breview\b"
    r"|\breview\s+sessions?\b"
    r"|\b(?:examen|parcial|quiz|prueba)\b[^.|]{0,12}\b(?:repaso|revisi[oó]n)\b"
    r"|\brepaso[ \t]{1,3}(?:del?|para)[ \t]{1,3}(?:el[ \t]{1,3})?"
    r"(?:examen|parcial|final|quiz|prueba)\b"
    r"|\bsesi[oó]n(?:es)?[ \t]{1,3}de[ \t]{1,3}(?:repaso|revisi[oó]n)\b",
    re.IGNORECASE,
)
CANCELLED = re.compile(
    r"\bcancell?ed\b|\b(?:cancelad|suspendid)[oa]s?\b", re.IGNORECASE
)
# Registrar deadlines ("add deadline", "last day to drop") are not coursework,
# even beside a date.
ADMIN = re.compile(
    r"\b(?:add|drop|withdraw(?:al)?|registration)\b[^.|]{0,20}"
    r"\bdeadline\b"
    # "fecha límite para dar de baja / matricularse / retirar la asignatura".
    r"|\bfecha[ \t]{1,3}l[ií]mite\b[^.|]{0,40}\b(?:baja|retiro|retirar|matr[ií]cula"
    r"|matricular(?:se)?|inscripci[oó]n|inscribirse|a[ñn]adir|agregar)\b",
    re.IGNORECASE,
)
# "El martes 3 de noviembre" before a date: a weekday that is not part of a title.
WEEKDAY_BEFORE_DATE = re.compile(
    rf"[ \t]{{1,3}}(?:{WEEKDAY_ES})[ \t,]{{0,3}}$", re.IGNORECASE
)
# "by 1:00 PM that lab day" and "on the following lab day" repeat every week
# and name no single assignment.
RECURRING = re.compile(
    r"\b(?:that|the\s+same|the\s+following|each)\s+(?:lab\s+|class\s+|lecture\s+)?day\b",
    re.IGNORECASE,
)
# A clock time at the start of a line: "11:59pm", "5 PM", "17:00", "noon".
WHEN = re.compile(
    r"\d{1,2}:\d{2}|\d{1,2}\s?[ap]\.?m\b|noon|medianoche|mediod[ií]a",
    re.IGNORECASE,
)
# Verbs that make the start of a line a descriptive sentence ("Problem sets are
# programming assignments", "Entries can be revised") rather than a name.
DESCRIBING = frozenset(
    {"are", "can", "will", "may", "son", "pueden", "podrán", "serán", "será"}
)
# A leading size requirement ("2,000-2,500 words") is not an assignment name.
LENGTH_UNITS = frozenset(
    {"word", "words", "page", "pages", "slide", "slides"}
    | {"palabra", "palabras", "página", "páginas", "diapositivas", "pagina", "paginas"}
)
# Rules and negations ("must", "there will be", "no final exam") describe
# policy rather than name an assignment.
POLICY = re.compile(
    r"\b(?:must|shall|should|cannot|can't|won't|never|not|required)\b"
    r"|\bno\b(?!\.)"
    r"|\b(?:there|you|your|each|every|students?)\b.*\b(?:will|can|may)\b"
    r"|\b(?:debe|deben|deber[aá]n?|nunca|tampoco|obligatori[oa]s?)\b"
    r"|\bse[ \t]{1,3}requiere\b"
    r"|\b(?:los[ \t]{1,3}estudiantes|cada|el[ \t]{1,3}estudiante)\b.*"
    r"\b(?:podr[aá]n?|pueden|puede)\b",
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
SENTENCE = re.compile(r"(?<=[A-Za-zÀ-ÿ]{3})[.?!]\s+(?=[A-ZÁÉÍÓÚÑ¿¡])")
# A label that ends in a number is the whole title when six or more words of
# description follow its colon, or three or more that end in a full stop: a
# long description or an instruction is not part of the name.
LABEL_END = re.compile(r"\d[A-Za-z]?$")
MIN_DESCRIPTION_WORDS = 6
MIN_INSTRUCTION_WORDS = 3
# A title stops where its date starts, and loses a trailing verb or preposition
# ("Homework 4 is", "Midterm on").
TRAILING = frozenset(
    {"is", "are", "was", "were", "will", "be", "on", "at", "by"}
    | {"es", "son", "será", "serán", "el", "del", "de", "para", "hasta", "antes"}
)
# Imperative instructions such as "Submit your report online" belong to the
# preceding assignment, even when they repeat its name.
CONTINUATION = re.compile(
    r"^(?:submit|upload|bring|include|write|read|complete|your|the|this"
    r"|entregue|suba|traiga|incluya|escriba|lea|su|sus|este|esta)\b",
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
NOTE_TRUNCATED = (
    f"Only the first {MAX_CANDIDATES} assignments were drafted. "
    "Upload the rest as a separate section."
)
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


class PrioritySuggestion(TypedDict):
    """A priority suggested from the syllabus's grading weights (advice only).

    ``percent`` is the weight of the whole ``category``, ``items`` how many
    drafts of the document belong to it and ``per_item`` their share
    (``percent / items``). ``quote`` and ``page`` are where the document states
    the weight. The review screen shows it and applies it only on a click
    (see :mod:`intake.weights`).
    """

    priority: str
    category: str
    percent: float
    items: int
    per_item: float
    quote: str
    page: int


class Candidate(TypedDict):
    """Draft assignment awaiting student review.

    ``due`` is a naive local ISO datetime (``YYYY-MM-DDTHH:MM``) or ``""`` when
    the student must supply it. ``minutes`` is ``None`` unless the source states
    an effort estimate (see :func:`effort`); the student can always change it.
    ``suggested_due`` is ``""`` unless ``due`` is empty because the source gave
    no year; then it may hold a date or datetime the student can accept with
    one click (see :mod:`intake.suggest`). It never changes ``due``.
    ``reader`` is ``"built-in"`` for these rules and ``"assistant"`` for a
    draft read by the student's model (see :mod:`intake.assisted`).
    ``document`` is added by the API after parsing: the id of the staged
    document the draft came from (see :mod:`intake.library`).
    ``priority_suggestion`` is present only when the document states a grade
    weight for the draft's category (see :class:`PrioritySuggestion`); it never
    changes ``priority``. ``kind`` is ``"assignment"``; ``kind_suggestion``
    is present only when the title names an exam or quiz (see
    :mod:`intake.kinds`), and it never changes ``kind``.
    """

    id: str
    title: str
    course: str
    due: str
    suggested_due: str
    minutes: int | None
    priority: str
    source: str
    page: int
    excerpt: str
    note: str
    needs_date_review: bool
    reader: str
    document: NotRequired[str]
    priority_suggestion: NotRequired[PrioritySuggestion]
    kind: NotRequired[str]
    kind_suggestion: NotRequired["KindAdvice"]


class KindAdvice(TypedDict):
    """An exam suggested from a draft's title (see :mod:`intake.kinds`)."""

    kind: str
    word: str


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
        # "Examen parcial el martes 1 de diciembre": the weekday goes with the date.
        title = WEEKDAY_BEFORE_DATE.sub("", title[: dated.start()])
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


class Context(NamedTuple):
    """How the dates of one document are read.

    ``workspace`` is the student's zone (a deadline in a named zone is
    converted to it) and ``day_first`` says the document is Spanish, so
    ``07/12/2026`` is 7 December (see :func:`intake.when.deadline`).
    """

    workspace: ZoneInfo | None = None
    day_first: bool = False

    def deadline(self, tail: str) -> tuple[str, str]:
        """Read the deadline in ``tail`` under this context."""
        return deadline(tail, self.workspace, day_first=self.day_first)


#: Month-first dates and no workspace zone: the reading every call used before
#: the context existed.
ENGLISH_CONTEXT = Context()


def shared_date(line: str, context: Context) -> tuple[str, str] | None:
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
    return context.deadline(f"{dates[0][0]} {tail}")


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
        "suggested_due": "",
        "minutes": minutes,
        "priority": "normal",
        "kind": "assignment",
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
    lines: list[str], origin: Origin, context: Context = ENGLISH_CONTEXT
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
    result = shared_date(lines[0], context)
    if result is None:
        result = context.deadline(excerpt[due.end() :] if due else excerpt)
    return build(title_of(lines), excerpt, result, origin)


def table_candidates(
    row_cells: list[str],
    line: str,
    table: Table,
    origin: Origin,
    context: Context,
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
    result = context.deadline(row_cells[table.date])
    cue = DUE.search(work)
    if not result[0] and cue and not DATE.search(work[cue.end() :]):
        # "Homework 1 due 11:59 pm" under a Date column supplies the time.
        result = context.deadline(f"{row_cells[table.date]} {work[cue.end() :]}")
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

    def __init__(self, source: str, context: Context) -> None:
        """Start with no course, no pending lines and no table."""
        self.source = source
        self.context = context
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
            found = candidate(self.pending, self.origin(), self.context)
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
            table_candidates(parsed, line, self.table, self.origin(), self.context)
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
    day_first = reads_day_first("\n".join(pages))
    scanner = Scanner(source, Context(workspace_zone(timezone), day_first))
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
