"""Decide, deterministically, whether a document is written in Spanish.

The only decision that depends on the answer is the order of a numeric date:
``7/12`` is 7 December in a Spanish document and July 12 in an English one
(see :func:`intake.when.deadline`). The score is a plain count, with no model
and no I/O, in the same spirit as the chat language choice in
``agent/messages.py`` (which scores one short message, with its own word
lists, and lives in a package this one does not import):

* words that are strongly Spanish and are not English words (``de``, ``las``,
  ``fecha``, ``entrega``, month and weekday names) and words with an accent
  or ``ñ`` count for Spanish;
* common English function words (``the``, ``of``, ``due``) count for English;
* the document is Spanish only when it has at least :data:`MIN_SPANISH` Spanish
  hits and :data:`MARGIN` times more of them than English hits.

Mixed or unclear text is *not* Spanish. That is the safe side: it keeps the
month-first reading (and the "order is ambiguous" review note) that English
documents always had. :func:`reads_day_first` adds one more veto: a document
that contains a date such as ``12/16/2026``, which only month-first can
explain, is month-first however Spanish its words are. Only the first
:data:`SAMPLE_CHARS` characters are scored, so the cost is bounded however long
the input is.
"""

import re
import unicodedata
from functools import lru_cache
from typing import Final

# Words that are Spanish and are not English. Ambiguous short words ("a",
# "no", "me", "he", "son", "sin", "sale") are left out on purpose, as are
# course words that English syllabi also use ("final", "lab", "quiz", "tutor").
_SPANISH_WORDS: Final = frozenset(
    {
        *("el", "la", "los", "las", "de", "del", "que", "y", "en", "un", "una"),
        *("por", "para", "con", "es", "se", "su", "sus", "al", "lo", "como"),
        *("fecha", "limite", "entrega", "entregar", "entregas", "vence", "plazo"),
        *("tarea", "tareas", "examen", "examenes", "parcial", "parciales"),
        *("proyecto", "proyectos", "laboratorio", "laboratorios", "practica"),
        *("curso", "clase", "clases", "semana", "semestre", "hora", "horas"),
        *("antes", "hasta", "desde", "cada", "durante", "nota", "notas"),
        *("estudiantes", "profesor", "profesora", "asignatura", "evaluacion"),
        *("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"),
        *("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio"),
        *("agosto", "septiembre", "setiembre", "octubre", "noviembre"),
        *("diciembre", "otono", "primavera", "verano", "medianoche", "mediodia"),
        *("pero", "tambien", "donde", "cuando", "esta", "este", "estos", "estas"),
    }
)
# Common English function words and course words, so a Spanish assignment name
# in English prose ("Tarea 1 is due ...") is not mistaken for Spanish.
_ENGLISH_WORDS: Final = frozenset(
    {
        *("the", "of", "and", "to", "in", "is", "it", "that", "for", "with", "on"),
        *("by", "at", "be", "will", "are", "was", "this", "your", "you", "must"),
        *("from", "or", "an", "as", "not", "all", "each", "please", "if", "can"),
        *("due", "late", "grade", "grades", "course", "homework", "assignment"),
        *("assignments", "exam", "exams", "week", "date", "dates", "submit"),
        *("have", "has", "their", "they", "which", "when", "about", "after"),
        *("before", "should", "may", "students", "student"),
    }
)
_WORD = re.compile(r"[^\W\d_]+")
_ACCENTED = re.compile(r"[áéíóúüñ¿¡]")
#: Spanish hits needed before the text can be called Spanish.
MIN_SPANISH: Final = 3
#: Spanish hits must be at least this many times the English hits. A schedule
#: written in English for a Spanish course (Spanish titles, English "due" and
#: "PM") is more than a quarter English and so is not Spanish.
MARGIN: Final = 4
# A slash date only month-first can explain: "12/16/2026" or "12/16" has no
# month 16. A score such as "5/20 puntos" is not a date.
_MONTH_FIRST_DATE = re.compile(
    r"(?<![\d/])(?:0?[1-9]|1[0-2])/(?:1[3-9]|2\d|3[01])(?:/\d{2,4})?(?![\d/])"
    r"(?![ \t]{0,2}(?:puntos?|pts?\b|points?|%))",
    re.IGNORECASE,
)
#: How much of a document is scored.
SAMPLE_CHARS: Final = 20_000


def fold(word: str) -> str:
    """Return ``word`` lower-cased with accents and ``ñ`` removed."""
    stripped = unicodedata.normalize("NFD", word.lower())
    return "".join(ch for ch in stripped if not unicodedata.combining(ch))


def evidence(text: str) -> tuple[int, int]:
    """Count ``(spanish, english)`` hits in the start of ``text``."""
    sample = text[:SAMPLE_CHARS].lower()
    spanish = 2 * sum(sample.count(mark) for mark in "¿¡")
    english = 0
    for word in _WORD.findall(sample):
        if _ACCENTED.search(word) or fold(word) in _SPANISH_WORDS:
            spanish += 1
        elif word in _ENGLISH_WORDS:
            english += 1
    return spanish, english


@lru_cache(maxsize=16)
def is_spanish(text: str) -> bool:
    """Return whether ``text`` is clearly Spanish (unsure means ``False``).

    The answer is cached for the last few texts: one document is asked about
    once per draft it yields.
    """
    spanish, english = evidence(text)
    return spanish >= MIN_SPANISH and spanish >= MARGIN * english


@lru_cache(maxsize=16)
def reads_day_first(text: str) -> bool:
    """Return whether numeric dates in ``text`` should be read day-first.

    The text must be Spanish (:func:`is_spanish`) and must not hold a slash date
    that only month-first can explain (``12/16/2026``): such a date shows the
    author writes month first, whatever the language of the words around it.
    """
    return is_spanish(text) and _MONTH_FIRST_DATE.search(text) is None
