"""Grading weights: read them, match them to drafts, suggest a priority.

A syllabus often says how the grade is made up ("Problem sets 30%", "Final
project 40%"). This module turns those statements into a small table and uses
it to *suggest* a triage priority for the drafts of the same document.

1. **Read the weights.** :func:`extract_weights` is the deterministic reader.
   It understands tables (pipe, tab or comma, with a weight column or with
   percent cells), lists (``Essays: 45%``, ``30% Homework`` under a grading
   heading) and sentences (``Problem sets are worth 30% of the grade``,
   ``problem sets (30%), a midterm (20%)``). A percent only counts when a
   category sits next to it and the text around it reads like a weight:
   penalties (``10% per day``), grade scales (``93-100%``), thresholds
   (``60% or higher``), requirements (``100% attendance required``),
   per-item shares (``20% each``) and totals are not weights. Points count
   only with a stated course total (``200 points out of 1000 total course
   points``). A category stated twice with different numbers is dropped.
   The grounded reader (:mod:`intake.assisted`) lets a model propose a
   category and a quote, then :func:`percent_for` parses the number from the
   quote with the same rules, so the model never supplies a number.
2. **Match a weight to a draft.** :func:`match_category` is conservative and
   explainable: a category that names a kind of work (exam, project, quiz,
   problem set, ...) matches a title that contains all its words (plural and
   case ignored, numbers must agree), the longest category wins and a tie is
   left unmatched; any other category (``Participation``) must equal the
   title. Nothing else is guessed.
3. **Suggest a priority.** :func:`annotate` divides a category's weight by the
   number of drafts that belong to it (the count the document lists), and
   :func:`suggest_priority` maps that per-item share: at least
   :data:`HIGH_FROM` percent of the course grade is High, under
   :data:`LOW_BELOW` percent is Low, anything between is Normal. Thresholds are
   absolute, so a course whose work is all small is not forced to have a
   High. The suggestion carries the weight's own quote and page; it never
   changes a draft's ``priority``.

Every pattern is linear in the text: quantifiers are bounded, lookarounds are
fixed-width and long inputs are walked with string methods, not backtracking
regexes. ``intake/tests/test_weights.py`` times hostile inputs.
"""

import csv
import re
import unicodedata
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from typing_extensions import TypedDict

from .documents import DATE, DUE, Candidate, PrioritySuggestion
from .layout import is_separator, plain, row

BUILT_IN = "built-in"
# A per-item share at or above this percent of the course grade is High...
HIGH_FROM = 15.0
# ...and below this percent it is Low. In between is Normal.
LOW_BELOW = 5.0
# A weight table longer than this is not a grading table.
MAX_WEIGHTS = 40
MAX_QUOTE = 300
MAX_CATEGORY_WORDS = 6
MAX_CATEGORY_CHARS = 60
# Characters of context kept before a category in a clipped quote.
EVIDENCE_LEAD = 40
# Lines after a grading heading in which ``30% Homework`` lists still count.
SECTION_LINES = 15
# Longest gap between a category and its number in a model's quote.
MAX_GAP = 40
LOOKAHEAD = 60
RANGE_LOOKBEHIND = 12
MAX_PERCENT = 100
# A draft excerpt shorter than this is never taken for a piece of a grading line.
MIN_EXCERPT = 4
# A table header is short; longer lines are never decoded as csv.
MAX_HEADER_CHARS = 500
MIN_COLUMNS = 2
# A trailing number in a category ("Response Paper 1") has at most this many digits.
MAX_NUMBER_DIGITS = 3
# Shortest word that may lose a plural "s" / "ies" (keeps "bus", "gas" whole).
MIN_PLURAL_LENGTH = 4

# Fold typographic dashes and quotes to ASCII; NFKC does the rest.
_FOLD = {
    # hyphen, non-breaking hyphen, figure dash, en dash, em dash, minus sign
    **dict.fromkeys((0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2212), "-"),
    # single and double typographic quotes
    **dict.fromkeys((0x2018, 0x2019), "'"),
    **dict.fromkeys((0x201C, 0x201D), '"'),
}


def _words(text: str) -> frozenset[str]:
    """Return the whitespace-separated words of ``text`` as a set."""
    return frozenset(text.split())


# "30%", "20 %", "12.5 percent", "10 per cent". The lookbehind refuses digits
# inside a longer number and the tail of a decimal; every quantifier is bounded.
PERCENT = re.compile(
    r"(?<![\w.,])(\d{1,3}(?:\.\d{1,2})?)\s{0,2}"
    r"(?:%|percent\b|per\s{0,2}cent\b|por\s{1,2}ciento\b)",
    re.IGNORECASE,
)
# "200 points out of 1000", counted only beside a course total (COURSE_TOTAL).
POINTS = re.compile(
    r"(?<![\w.,])(\d{1,5})\s{0,2}(?:points?|pts?\b\.?)\s{0,2}"
    r"(?:out\s{1,2}of|of|/)\s{0,2}(?:the\s{1,2})?(?:total\s{1,2})?(\d{1,5})(?!\d)",
    re.IGNORECASE,
)
COURSE_TOTAL = re.compile(
    r"\b(?:total|course|overall|final)\s{1,3}(?:course\s{1,3})?"
    r"(?:points?|grade|marks?)\b",
    re.IGNORECASE,
)
# The number is the upper end of a range ("93-100%", "90 to 92%"). A spaced
# hyphen ("Response Paper 1 - 10%") is a separator, not a range.
RANGE_BEFORE = re.compile(r"\d(?:-|\s{1,2}(?:to|a)\s{1,2})$", re.IGNORECASE)
# What may follow a weight. Anything else ("per day", "or higher", "of
# students", "attendance required", "each") means it is not a weight.
AFTER_OK = re.compile(
    r"\s{0,3}(?:$|[)\]}.,;:!|/]|-\s"
    r"|of\s{1,3}(?:the|your|their|a)\s{1,3}(?:[a-z]{1,10}\s{1,3}){0,2}"
    r"(?:grade|mark|score)"
    r"|of\s{1,3}(?:the\s{1,3})?(?:total|course|final|overall)\b"
    r"|(?:and|plus|total|course)\b|&|toward"
    # Spanish: "de la nota final", "de la calificación", "del total", "y".
    r"|del?\s{1,3}(?:(?:la|su|tu)\s{1,3})?(?:[a-záéíóú]{1,12}\s{1,3}){0,2}"
    r"(?:nota|calificaci[oó]n|puntuaci[oó]n|total|curso)\b|y\b)",
    re.IGNORECASE,
)
# "of the final grade" after a number, with an optional verb after it.
GRADE_CLAUSE = re.compile(
    r"(?:of\s{1,3}(?:the|your|their)\s{1,3}"
    r"(?:(?:final|course|total|overall|class)\s{1,3}){0,2}(?:grade|mark)s?"
    r"(?:\s{1,3}(?:is\s{1,3}based\s{1,3}on|is\s{1,3}determined\s{1,3}by"
    r"|will\s{1,3}be\s{1,3}(?:from|based\s{1,3}on)|comes?\s{1,3}from|is|are))?"
    # "de la nota final", optionally followed by a verb ("se basa en").
    r"|de\s{1,3}(?:la|su|tu)\s{1,3}(?:nota|calificaci[oó]n)"
    r"(?:\s{1,3}(?:final|total|global))?"
    r"(?:\s{1,3}(?:se\s{1,3}basa\s{1,3}en|se\s{1,3}calcula\s{1,3}(?:con|de)"
    r"|corresponde\s{1,3}a|es|son))?)"
    r"\s{0,3}[:,]?\s{0,3}",
    re.IGNORECASE,
)
PREPOSITION = re.compile(r"(?:on|for|from|in)\s{1,3}", re.IGNORECASE)
# "Grades are based on problem sets" -> "problem sets".
PREFIX = re.compile(
    r"^.*\b(?:based\s{1,3}on|consist(?:s|ing)?\s{1,3}of|made\s{1,3}up\s{1,3}of"
    r"|composed\s{1,3}of|comprised\s{1,3}of|includes?|including|as\s{1,3}follows"
    r"|determined\s{1,3}by|calculated\s{1,3}from|computed\s{1,3}from"
    r"|derived\s{1,3}from"
    # Spanish: "La nota se basa en ...", "consta de ...", "se compone de ...".
    r"|se\s{1,3}(?:basa|compone|calcula|determina)\s{1,3}(?:en|de|por|con)"
    r"|consta\s{1,3}de|est[aá]\s{1,3}compuesta\s{1,3}por)\b\s{0,3}",
    re.IGNORECASE,
)
# A heading that opens a grading section.
SECTION_HEAD = re.compile(
    r"^\W{0,4}(?:course\s{1,3})?(?:grading|grades?|evaluation|assessments?|marking"
    r"|weights?|grade\s{1,3}(?:breakdown|distribution|weights?|components?|policy)"
    r"|how\s{1,3}(?:you|students)\s{1,3}(?:will\s{1,3}be|are)\s{1,3}graded)\b"
    r"[^.]{0,40}$",
    re.IGNORECASE,
)
# Spanish headings: "Evaluación", "Sistema de evaluación", "Calificación",
# "Criterios de evaluación", "Ponderación", "Distribución de la nota". A line
# with a digit is a statement ("Evaluación continua: 40%"), not a heading.
SECTION_HEAD_ES = re.compile(
    r"^\W{0,4}(?:(?:sistema|criterios)\s{1,3}de\s{1,3}(?:evaluaci[oó]n|calificaci[oó]n)"
    r"|evaluaci[oó]n|calificaci[oó]n(?:es)?|ponderaci[oó]n|porcentajes?"
    r"|distribuci[oó]n\s{1,3}de\s{1,3}(?:la\s{1,3})?(?:nota|calificaci[oó]n))\b"
    r"[^.\d]{0,40}$",
    re.IGNORECASE,
)
# A table header cell that says the column holds weights.
WEIGHT_HEADER = re.compile(
    r"(?:weights?|%|percent(?:age)?|(?:%|percent(?:age)?)\s{1,3}of\s{1,3}"
    r"(?:the\s{1,3})?(?:(?:final|course|total)\s{1,3})?grade"
    r"|grade\s{0,3}(?:%|weights?|percent(?:age)?)"
    r"|pesos?|porcentajes?|ponderaci[oó]n|valor|%\s{0,3}(?:de\s{1,3}la\s{1,3})?nota)",
    re.IGNORECASE,
)
# A table header cell that names the kind of work in each row.
ASSESSMENT_HEADER = re.compile(
    r"(?:assessments?|components?|category|categories|items?|assignments?|work"
    r"|deliverables?|graded\s{1,3}(?:work|items?)|activity|activities"
    r"|(?:course\s{1,3})?work\s{1,3}type|evaluations?"
    r"|evaluaci[oó]n(?:es)?|componentes?|actividad(?:es)?|categor[ií]as?"
    r"|rubros?|elementos?|tipo\s{1,3}de\s{1,3}(?:actividad|evaluaci[oó]n))",
    re.IGNORECASE,
)
# A table cell that is only a number, with the unit optional under a header.
BARE_CELL = re.compile(
    r"[\s(]{0,3}(\d{1,3}(?:\.\d{1,2})?)\s{0,2}(%|percent|per\s{0,2}cent)?[\s)]{0,3}",
    re.IGNORECASE,
)
SENTENCE_END = re.compile(r"(?<=[.!?])\s{1,3}(?=[A-Z])")
LIST_NUMBER = re.compile(r"^\d{1,2}[.)]\s{1,3}")
GRADE_LETTER = re.compile(r"[A-F][+-]?")
WORD_EDGES = ".,;:()[]\"'"
TEXT_EDGES = " ()[]:,.;-"
LEFT_JUNK = " ),;:.]|-"
RIGHT_JUNK = " (:=~-[{|*>"

# Words that make a phrase a policy, not a category.
BAD_WORDS = _words(
    "required mandatory must lose loses lost penalty penalties penalized deducted"
    " deduction deductions late per each off minimum maximum least most students"
    " student not will should may can if when than about approximately only best"
    " lowest highest dropped drop every any all at less more over under below"
    " above"
    # Spanish policy words ("obligatorio", "penalización", "cada"). Words that
    # are also English ("no", "si", "se") are left out so English is unchanged.
    " obligatorio obligatoria obligatorios obligatorias requerido requerida"
    " penalización penalizacion penalizaciones descuento descuentos pierde"
    " pierden cada mínimo minimo máximo maximo estudiante estudiantes"
    " podrá podrán deberá deberán debe deben cuando menos sobre"
)
STOP_WORDS = _words("so and or the a an it this that is are was were of y o el la los")
NOT_CATEGORIES = frozenset(
    {
        "total",
        "sum",
        "grand total",
        "overall",
        "grade",
        "grades",
        "total grade",
        "final grade",
        "course grade",
        "course total",
        "total points",
        "points",
        "percent",
        "percentage",
        "weight",
        "weights",
        "remaining",
        "rest",
    }
)
# Cue words that sit between a category and its number.
TRAILING_WORDS = _words(
    "is are was were be will worth counts count for toward towards makes make up"
    " accounts account weighted weighs weight weights the remaining rest now"
    " becomes become comprise comprises at equal equals to has have carries carry"
    " as"
    # Spanish: "vale 20 %", "equivale a", "corresponde a", "representa", "cuenta".
    " vale valen equivale equivalen corresponde corresponden representa"
    " representan pesa pesan cuenta cuentan es son será serán el la los las"
    " del de un una al"
)
LEADING_WORDS = _words(
    "and plus also the a an then with & our your el la los las un una"
)
JOINERS = frozenset({"and", "plus", "&"})
# The Spanish "and". Only the lower-case word counts, so an English label such
# as "Part Y" is not read as a joiner.
SPANISH_AND = "y"


def _joiner(word: str) -> bool:
    """Report whether ``word`` joins two categories ("and", "plus", "y")."""
    return word.casefold() in JOINERS or word == SPANISH_AND


# Words that name a kind of coursework: a category with one of them matches any
# title that contains the category's words.
HEADS = _words(
    "exam midterm quiz test homework hw pset assignment lab project paper essay"
    " report presentation reflection worksheet exercise assessment"
    # Spanish (accents folded and plurals stemmed, as tokens() does).
    " examen parcial tarea laboratorio proyecto ensayo informe presentacion"
    " reflexion taller practica cuestionario prueba"
)
# Dropped from the end of a category ("homework assignments" -> "homework").
GENERIC = frozenset({"assignment", "exercise", "task", "work", "component", "item"})
MATCH_STOP_WORDS = frozenset(
    {"the", "a", "an", "of", "and", "for", "on", "in"}
    | {"el", "los", "las", "de", "del", "una", "para"}
)
# Spanish plurals of course nouns, listed one by one because a suffix rule for
# "-ales" or "-enes" would also change English words ("rationales", "genes").
SPANISH_PLURALS = {
    "examenes": "examen",
    "parciales": "parcial",
    "talleres": "taller",
}
# "finales" is left out on purpose: it is also the English plural of "finale".


class Weight(TypedDict):
    """One stated grade weight and the text it came from.

    ``category`` is the name as the document writes it, ``percent`` the share
    of the course grade (0-100], ``quote`` the source text and ``page`` its
    1-based page. ``reader`` is ``"built-in"`` or ``"assistant"``.
    """

    category: str
    percent: float
    quote: str
    page: int
    reader: str


class Amount(NamedTuple):
    """A number in a text that may be a weight, and where it sits."""

    start: int
    end: int
    value: float
    plain_after: bool


class _Table(NamedTuple):
    """The columns of a table whose header names a weight column."""

    delimiter: str
    width: int
    category: int
    weight: int


def fold(text: str) -> str:
    """Return ``text`` in Unicode NFKC with typographic dashes and quotes as ASCII."""
    return unicodedata.normalize("NFKC", text).translate(_FOLD)


def amounts(text: str) -> list[Amount]:
    """Find percentages (and points of a stated course total) that may be weights.

    A number is skipped when it is out of range, the end of a range
    (``93-100%``) or not in ``(0, 100]``. ``plain_after`` says whether the text
    after it reads like the end of a weight statement (see :data:`AFTER_OK`).
    """
    found = [
        Amount(m.start(), m.end(), float(m.group(1)), _ends_cleanly(text, m.end()))
        for m in PERCENT.finditer(text)
        if 0 < float(m.group(1)) <= MAX_PERCENT
        and not RANGE_BEFORE.search(
            text, max(0, m.start() - RANGE_LOOKBEHIND), m.start()
        )
    ]
    if COURSE_TOTAL.search(text):
        for m in POINTS.finditer(text):
            part, whole = float(m.group(1)), float(m.group(2))
            if 0 < part <= whole:
                value = round(part * 100 / whole, 2)
                found.append(
                    Amount(m.start(), m.end(), value, _ends_cleanly(text, m.end()))
                )
    return sorted(found)


def _ends_cleanly(text: str, end: int) -> bool:
    """Report whether the text after ``end`` can end a weight statement."""
    return AFTER_OK.match(text[end : end + LOOKAHEAD]) is not None


def _words_ok(words: list[str]) -> bool:
    """Check the words of a candidate category (policy words, digits, letters)."""
    lowered = [w.strip(WORD_EDGES).casefold() for w in words]
    if any(w in BAD_WORDS for w in lowered) or all(w in STOP_WORDS for w in lowered):
        return False
    if " ".join(lowered) in NOT_CATEGORIES:
        return False
    digits = [i for i, w in enumerate(lowered) if any(ch.isdigit() for ch in w)]
    if digits and (
        digits != [len(words) - 1]
        or len(words) < MIN_COLUMNS
        or len(lowered[-1]) > MAX_NUMBER_DIGITS
    ):
        return False
    return not GRADE_LETTER.fullmatch(" ".join(words))


def category_name(raw: str) -> str:
    """Return ``raw`` as a category name, or ``""`` when it cannot be one."""
    words = raw.split()
    first = 0
    while first < len(words) and (
        words[first].casefold() in LEADING_WORDS or words[first] == SPANISH_AND
    ):
        first += 1
    name = " ".join(words[first:]).strip(TEXT_EDGES)
    words = name.split()
    if not 1 <= len(words) <= MAX_CATEGORY_WORDS or len(name) > MAX_CATEGORY_CHARS:
        return ""
    if any(ch in name for ch in "%=<>$"):
        return ""
    return name if _words_ok(words) else ""


def _name_before(left: str, *, later: bool) -> str:
    """Read the category from the text before a number.

    ``later`` is true for a number after the first in its sentence, so the
    words after the last ``and`` count ("... (30%) and a final project (50%)").
    """
    text = left.lstrip(LEFT_JUNK).rstrip(RIGHT_JUNK)
    text = text[max(text.rfind(c) for c in ",;:|") + 1 :]
    prefix = PREFIX.match(text)
    if prefix:
        text = text[prefix.end() :]
    words = text.split()
    if later:
        cut = max((i for i, w in enumerate(words) if _joiner(w)), default=-1)
        words = words[cut + 1 :]
    while words and words[-1].casefold().strip(WORD_EDGES) in TRAILING_WORDS:
        words.pop()
    return category_name(" ".join(words))


def _has_policy_word(text: str) -> bool:
    """Report whether ``text`` has a word that makes a phrase a policy."""
    return any(w.strip(WORD_EDGES).casefold() in BAD_WORDS for w in text.split())


def _name_after(text: str, found: Amount, stop: int, *, in_section: bool) -> str:
    """Read the category from the text after a number that opens a line.

    Used for ``30% Homework`` (only inside a grading section) and
    ``30% of the grade is based on problem sets`` (anywhere). The caller has
    checked that the number opens the line.
    """
    right = text[found.end : stop].lstrip(" :-)].|")
    clause = GRADE_CLAUSE.match(right)
    if clause:
        right = right[clause.end() :]
    elif not in_section:
        return ""
    preposition = PREPOSITION.match(right)
    if preposition:
        right = right[preposition.end() :]
    end = min((i for i in (right.find(c) for c in ".;|") if i >= 0), default=len(right))
    if _has_policy_word(right[:end]):
        return ""
    cut = min((i for i in (right.find(c) for c in ",(") if 0 <= i < end), default=end)
    return category_name(right[:cut])


def _prose(text: str, *, in_section: bool) -> list[tuple[str, float]]:
    """Return ``(category, percent)`` pairs stated in one sentence or line."""
    numbers = amounts(text)
    pairs: list[tuple[str, float]] = []
    consumed = 0
    # Only the first number can open the line (``30% Homework``); checked once.
    opens_line = (
        bool(numbers)
        and not LIST_NUMBER.sub("", text[: numbers[0].start].strip(" \t•*>#-")).strip()
    )
    for index, found in enumerate(numbers):
        name = ""
        if found.plain_after:
            name = _name_before(text[consumed : found.start], later=index > 0)
        stop = numbers[index + 1].start if index + 1 < len(numbers) else len(text)
        after = consumed
        if not name and index == 0 and opens_line:
            name = _name_after(text, found, stop, in_section=in_section)
            after = stop if name else after
        consumed = max(after, found.end)
        tail = GRADE_CLAUSE.match(text[found.end : found.end + LOOKAHEAD])
        if tail and not after > found.end:
            consumed = found.end + tail.end()
        if name:
            pairs.append((name, found.value))
    return pairs


def _cell_value(cell: str, *, bare: bool) -> float | None:
    """Read a table cell that holds only a weight; bare numbers need a header."""
    found = BARE_CELL.fullmatch(cell)
    if found is None or (found.group(2) is None and not bare):
        return None
    value = float(found.group(1))
    return value if 0 < value <= MAX_PERCENT else None


def _header(line: str) -> _Table | None:
    """Recognise a table header row that has a weight column."""
    if len(line) > MAX_HEADER_CHARS:
        return None
    delimiter = "|" if line.count("|") >= MIN_COLUMNS else "\t" if "\t" in line else ","
    cells = _split(line, _Table(delimiter, 0, 0, 0))
    if (
        cells is None
        or len(cells) < MIN_COLUMNS
        or any(len(c) > MAX_CATEGORY_CHARS for c in cells)
    ):
        return None
    heads = [plain(c).strip(" :").casefold() for c in cells]
    weight = next((i for i, c in enumerate(heads) if WEIGHT_HEADER.fullmatch(c)), None)
    if weight is None:
        return None
    others = [i for i, c in enumerate(heads) if c and i != weight]
    named = [i for i in others if ASSESSMENT_HEADER.fullmatch(heads[i])]
    # A recognised assessment header wins; otherwise the category column must
    # be the only other named column ("Week, Topic, Weight" has no clear one).
    category = named[0] if named else others[0] if len(others) == 1 else None
    if category is None:
        return None
    return _Table(delimiter, len(cells), category, weight)


def _split(line: str, table: _Table) -> list[str] | None:
    """Split ``line`` into the cells of a ``table`` row, or ``None``."""
    if table.delimiter == ",":
        try:
            parsed = [c.strip() for c in next(csv.reader([line]), [])]
        except csv.Error:
            # A field over the csv module's size limit is prose, not a row.
            return None
        return parsed if table.width in (0, len(parsed)) else None
    return row(line)


def _table_pair(cells: list[str], table: _Table) -> tuple[str, float] | None:
    """Read one row of a table with a known weight column."""
    if max(table.category, table.weight) >= len(cells):
        return None
    value = _cell_value(plain(cells[table.weight]), bare=True)
    name = category_name(plain(cells[table.category]))
    return (name, value) if name and value is not None else None


def _loose_pair(cells: list[str]) -> tuple[str, float] | None:
    """Read a row with no header: exactly one percent cell and a category cell."""
    values = [(i, _cell_value(plain(c), bare=False)) for i, c in enumerate(cells)]
    percents = [(i, v) for i, v in values if v is not None]
    if len(percents) != 1:
        return None
    index, value = percents[0]
    for position, cell in enumerate(cells):
        name = category_name(plain(cell)) if position != index else ""
        if name:
            return (name, value)
    return None


def _evidence(quote: str, name: str) -> str:
    """Cut ``quote`` to :data:`MAX_QUOTE` characters around ``name``.

    A short quote is returned whole. In a longer one the cut starts a little
    before the category, so the stored evidence still shows the category and
    its number.
    """
    if len(quote) <= MAX_QUOTE:
        return quote
    at = max(0, quote.casefold().find(name.casefold()))
    start = max(0, at - EVIDENCE_LEAD)
    return quote[start : start + MAX_QUOTE]


class _Reader:
    """Walks the lines of a document, keeping the grading-section and table state."""

    def __init__(self) -> None:
        """Start with no open section or table."""
        self.found: list[Weight] = []
        self.section = 0
        self.table: _Table | None = None
        self.page = 1

    def add(self, pairs: Iterable[tuple[str, float]], quote: str) -> None:
        """Record ``pairs`` read from ``quote`` on the current page."""
        for name, percent in pairs:
            self.found.append(
                {
                    "category": name,
                    "percent": percent,
                    "quote": _evidence(quote, name),
                    "page": self.page,
                    "reader": BUILT_IN,
                }
            )

    def line(self, raw: str) -> None:
        """Read one physical line."""
        text = plain(fold(raw)).strip()
        if not text:
            self.table = None
            return
        if self.section:
            self.section -= 1
        # A delimited header such as "Assessment,Weight" also looks like a
        # grading heading, so tables are tried first.
        if self._table_row(raw, text):
            return
        heading = SECTION_HEAD.match(text) or SECTION_HEAD_ES.match(text)
        if heading and len(text) <= MAX_CATEGORY_CHARS:
            self.section = SECTION_LINES
            self.table = None
            return
        sentences = SENTENCE_END.split(text)
        for sentence in sentences:
            quote = raw.strip() if len(sentences) == 1 else sentence
            self.add(_prose(sentence, in_section=self.section > 0), quote)

    def _table_row(self, raw: str, text: str) -> bool:
        """Read a delimited row; report whether the line was a table line."""
        if is_separator(text):
            return self.table is not None
        header = _header(text)
        if header is not None:
            self.table = header
            return True
        if self.table is not None:
            cells = _split(text, self.table)
            if cells is None:
                self.table = None
                return False
            pair = _table_pair(cells, self.table)
            if pair:
                self.add([pair], raw.strip())
            return True
        cells = row(text)
        pair = _loose_pair(cells) if cells else None
        if pair:
            self.add([pair], raw.strip())
            return True
        return False


def key(category: str) -> str:
    """Return the identity of a category: its words, stemmed, in order."""
    return " ".join(tokens(category))


def settle(weights: Iterable[Weight]) -> list[Weight]:
    """Keep one weight per category, dropping a category that has two values."""
    values: dict[str, set[float]] = {}
    for found in weights:
        values.setdefault(key(found["category"]), set()).add(found["percent"])
    settled: list[Weight] = []
    seen: set[str] = set()
    for found in weights:
        name = key(found["category"])
        if name and name not in seen and len(values[name]) == 1:
            seen.add(name)
            settled.append(found)
    return settled[:MAX_WEIGHTS]


def read_weights(pages: Sequence[str]) -> list[Weight]:
    """Read every grade weight a document states, without settling conflicts.

    A category stated twice is listed twice. Callers that merge these with
    another reader's weights settle the combined list once (:func:`settle`),
    so a conflict in the document cannot be hidden by quoting one side.
    """
    reader = _Reader()
    for number, page in enumerate(pages, 1):
        reader.page = number
        reader.table = None
        for raw in page.splitlines():
            reader.line(raw)
    return reader.found


def extract_weights(pages: Sequence[str]) -> list[Weight]:
    """Read the grade weights a document states, from its page texts.

    Returns:
        One weight per category in the order stated, each with its source line
        and page. A category stated with two different numbers is left out.
        Empty when the document states none.
    """
    return settle(read_weights(pages))


def _find_whole(text: str, part: str) -> int:
    """Return where ``part`` first occurs in ``text`` on word boundaries, or -1."""
    at = text.find(part)
    while at >= 0:
        before = text[at - 1] if at else " "
        after = text[at + len(part)] if at + len(part) < len(text) else " "
        if not before.isalnum() and not after.isalnum():
            return at
        at = text.find(part, at + 1)
    return -1


def percent_for(category: str, quote: str) -> float | None:
    """Parse the weight of ``category`` from a quote of the document.

    This is the only place a model-proposed weight gets its number: from the
    quote, by the same filters as the rules. The number must sit within
    :data:`MAX_GAP` characters after the category, or directly before it, and
    a number that could belong to either neighbour is refused.

    Returns:
        The percent, or ``None`` when the category is not in the quote or no
        single number can be told to belong to it.
    """
    text = " ".join(fold(quote).split())
    name = " ".join(fold(category).split()).lower()
    lowered = text.lower()
    if not name or len(lowered) != len(text):
        return None
    at = _find_whole(lowered, name)
    if at < 0:
        return None
    end = at + len(name)
    numbers = amounts(text)
    after = next((n for n in numbers if n.start >= end), None)
    before = next((n for n in reversed(numbers) if n.end <= at), None)
    if (
        after is not None
        and after.plain_after
        and _entry_gap_ok(text[end : after.start])
    ):
        owned = before is not None and _owned_by_earlier(text[before.end : at])
        if before is None or owned or not _gap_ok(text[before.end : at]):
            return after.value
        return None
    if before is not None and not text[before.end : at].strip(" :-)].|"):
        return before.value
    return None


def _gap_ok(gap: str) -> bool:
    """Check that a number is close to its category and in the same sentence."""
    return len(gap) <= MAX_GAP and ". " not in gap


def _entry_gap_ok(gap: str) -> bool:
    """Check that the text between a category and the number after it is one entry.

    One separator may follow the category (``Labs: 30%``, ``Labs, 30%``); any
    later ``;``, ``,``, ``:`` or ``|`` starts another entry, so the number
    belongs to that one.
    """
    rest = gap.lstrip(" ").removeprefix(":").removeprefix(",")
    return _gap_ok(gap) and not any(c in rest for c in ",;:|")


def _owned_by_earlier(gap: str) -> bool:
    """Report whether the number before a category belongs to an earlier one."""
    return any(c in gap for c in ",;|") or " and " in gap.lower()


def spanish_singular(word: str) -> str | None:
    """Return the singular of a Spanish plural course noun, else ``None``.

    ``examenes`` -> ``examen``, ``presentaciones`` -> ``presentacion``,
    ``parciales`` -> ``parcial``, ``talleres`` -> ``taller``.
    """
    if word in SPANISH_PLURALS:
        return SPANISH_PLURALS[word]
    if word.endswith(("ciones", "siones")):
        return word[:-2]
    return None


def stem(word: str) -> str:
    """Return a crude singular of ``word`` (``quizzes`` -> ``quiz``).

    Spanish plurals of course nouns work too (see :func:`spanish_singular`).
    """
    singular = spanish_singular(word)
    if singular is not None:
        return singular
    if word.endswith("zzes"):
        return word[:-3]
    if word.endswith("ies") and len(word) > MIN_PLURAL_LENGTH:
        return word[:-3] + "y"
    if word.endswith(("sses", "ches", "shes", "xes")):
        return word[:-2]
    if (
        word.endswith("s")
        and len(word) >= MIN_PLURAL_LENGTH
        and not word.endswith(("ss", "us", "is"))
    ):
        return word[:-1]
    return word


def tokens(text: str) -> list[str]:
    """Return the stemmed content words of ``text`` ("Problem Sets" -> ["pset"])."""
    # Accents are dropped so "Exámenes" and "examenes" are one word.
    plain_text = "".join(
        ch
        for ch in unicodedata.normalize("NFKD", fold(text).casefold())
        if not unicodedata.combining(ch)
    )
    words = [stem(w) for w in re.findall(r"[a-z0-9]+", plain_text)]
    words = [w for w in words if w not in MATCH_STOP_WORDS]
    merged: list[str] = []
    for word in words:
        if word == "set" and merged and merged[-1] == "problem":
            merged[-1] = "pset"
        else:
            merged.append(word)
    return merged


def _split_numbers(words: list[str]) -> tuple[list[str], list[str]]:
    """Split trailing numbers off ``words``: ``(core, numbers)``."""
    end = len(words)
    while end and words[end - 1].isdigit():
        end -= 1
    return words[:end], words[end:]


def _contains(words: list[str], part: list[str]) -> bool:
    """Report whether ``part`` occurs in ``words`` as a run of whole words."""
    size = len(part)
    return bool(size) and any(
        words[i : i + size] == part for i in range(len(words) - size + 1)
    )


def _matches(title: list[str], name: list[str]) -> int:
    """Return how many words of category ``name`` match ``title`` (0: no match)."""
    core, numbers = _split_numbers(name)
    trimmed = list(core)
    while len(trimmed) > 1 and trimmed[-1] in GENERIC:
        trimmed.pop()
    if any(w in HEADS for w in trimmed):
        return len(trimmed + numbers) if _contains(title, trimmed + numbers) else 0
    title_core, title_numbers = _split_numbers(title)
    same = title_core == core and (not numbers or numbers == title_numbers)
    return len(name) if same else 0


def match_category(title: str, weights: Sequence[Weight]) -> Weight | None:
    """Return the weight whose category the draft ``title`` belongs to, if clear.

    Returns:
        The best (longest) matching category, or ``None`` when nothing matches
        or two different categories match equally well.
    """
    words = tokens(title)
    best = 0
    winners: list[Weight] = []
    for found in weights:
        size = _matches(words, tokens(found["category"]))
        if size > best:
            best, winners = size, [found]
        elif size == best and size:
            winners.append(found)
    return winners[0] if len(winners) == 1 else None


def suggest_priority(per_item: float) -> str:
    """Map a per-item share of the course grade to ``low``, ``normal`` or ``high``."""
    if per_item >= HIGH_FROM:
        return "high"
    return "low" if per_item < LOW_BELOW else "normal"


def _is_statement(draft: Candidate, statements: set[str]) -> bool:
    """Report whether ``draft`` is a grading statement, not an assignment."""
    excerpt = draft["excerpt"]
    shown = excerpt.strip()
    # The excerpt holds the statement, or is a piece of it (the assistant may
    # quote only "Final project" of "Final project: 24% of the grade").
    same_text = any(
        statement in excerpt
        or (
            len(shown) >= MIN_EXCERPT
            and statement.startswith(shown)
            and not statement[len(shown) : len(shown) + 1].isalnum()
        )
        for statement in statements
    )
    return same_text and DUE.search(excerpt) is None and DATE.search(excerpt) is None


def annotate(drafts: Sequence[Candidate], weights: Sequence[Weight]) -> None:
    """Attach a ``priority_suggestion`` to each draft that has a clear category.

    The per-item share is the category's weight divided by the number of
    drafts in ``drafts`` that belong to it. A draft's own ``priority`` is never
    changed, and drafts with no clear category get no suggestion. A draft the
    reader made from a grading statement itself ("Final project: 40% of the
    grade", no due cue or date) is not an assignment, so it is neither counted
    nor annotated.
    """
    statements = {found["quote"].strip() for found in weights}
    matched = [
        (
            draft,
            None
            if _is_statement(draft, statements)
            else match_category(draft["title"], weights),
        )
        for draft in drafts
    ]
    counts: dict[str, int] = {}
    for _, found in matched:
        if found is not None:
            counts[key(found["category"])] = counts.get(key(found["category"]), 0) + 1
    for draft, found in matched:
        if found is None:
            continue
        items = counts[key(found["category"])]
        share = found["percent"] / items
        suggestion: PrioritySuggestion = {
            # Classified on the exact share; rounding is for display only.
            "priority": suggest_priority(share),
            "category": found["category"],
            "percent": found["percent"],
            "items": items,
            "per_item": round(share, 2),
            "quote": found["quote"],
            "page": found["page"],
        }
        draft["priority_suggestion"] = suggestion
