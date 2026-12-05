"""Small bilingual building blocks for student-facing dates, times and lists.

The English forms are the ones the plan explanations always used (``Wed, Nov
25``, ``9:30 AM``), so English text is unchanged. The Spanish forms are the
neutral Latin-American ones a student would write: ``mié 25 nov``,
``09:30`` (24-hour, as the UI), ``a, b y c``. Every helper takes the request's
:data:`~scheduling.language.Lang`.
"""

from datetime import date, datetime, time
from typing import Final

from .language import Lang

HALF_DAY: Final = 12  # Hours on a 12-hour clock face.

# Monday first, as ``date.weekday()`` counts.
WEEKDAYS_EN: Final = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
WEEKDAYS_ES: Final = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)
# "Los lunes ... los domingos": only the two ending in a vowel take an "s".
WEEKDAYS_PLURAL_ES: Final = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábados",
    "domingos",
)
_WEEKDAYS_SHORT_ES: Final = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
# January first; "sept" is the common Latin-American short form.
_MONTHS_SHORT_ES: Final = (
    "ene",
    "feb",
    "mar",
    "abr",
    "may",
    "jun",
    "jul",
    "ago",
    "sept",
    "oct",
    "nov",
    "dic",
)
_PAIR: Final = 2


def weekday_name(lang: Lang, index: int) -> str:
    """Name a weekday in full (``Monday`` / ``lunes``); ``index`` 0 is Monday."""
    return WEEKDAYS_ES[index] if lang == "es" else WEEKDAYS_EN[index]


def short_weekday(lang: Lang, day: date) -> str:
    """Abbreviate a weekday: ``Wed`` / ``mié``."""
    return _WEEKDAYS_SHORT_ES[day.weekday()] if lang == "es" else f"{day:%a}"


def short_date(lang: Lang, day: date) -> str:
    """Name a date without the weekday: ``Nov 25`` / ``25 nov``."""
    if lang == "es":
        return f"{day.day} {_MONTHS_SHORT_ES[day.month - 1]}"
    return f"{day:%b} {day.day}"


def day_label(lang: Lang, day: date) -> str:
    """Name a local day: ``Wed, Nov 25`` / ``mié 25 nov`` (no zero padding)."""
    if lang == "es":
        return f"{short_weekday(lang, day)} {short_date(lang, day)}"
    return f"{day:%a}, {day:%b} {day.day}"


def meridiem(lang: Lang, hour: int) -> str:
    """Return ``AM``/``PM`` in English; Spanish uses a 24-hour clock, so ``""``."""
    if lang == "es":
        return ""
    return "AM" if hour < HALF_DAY else "PM"


def clock(lang: Lang, value: datetime | time, *, minutes: bool = True) -> str:
    """Format a wall-clock time: ``9:30 AM`` / ``09:30`` (24-hour, as the UI).

    In English, with ``minutes`` off, whole hours drop their ``:00``
    (``3 PM``). Spanish always shows ``HH:MM`` (``16:00``).
    """
    if lang == "es":
        return f"{value.hour:02d}:{value.minute:02d}"
    text = f"{value.hour % HALF_DAY or HALF_DAY}"
    if minutes or value.minute:
        text += f":{value.minute:02d}"
    return f"{text} {meridiem(lang, value.hour)}"


def at_clock(lang: Lang, value: time) -> str:
    """A time as it follows "before"/"after": ``10:00 PM`` / ``las 22:00``.

    Spanish names the hour with its article, which is singular for one
    o'clock (``la 01:00``, ``la 13:00``).
    """
    text = clock(lang, value)
    if lang != "es":
        return text
    return ("la " if value.hour % HALF_DAY == 1 else "las ") + text


def join_es(parts: list[str] | tuple[str, ...]) -> str:
    """Join Spanish items as ``a``, ``a y b`` or ``a, b y c``.

    ``y`` becomes ``e`` before a word that starts with an "i" sound
    (``Física e Inglés``), as Spanish spelling asks.
    """
    if not parts:
        return ""
    *rest, last = parts
    if not rest:
        return last
    word = last.lower()
    conjunction = "e" if word.startswith(("i", "í", "hi", "hí")) else "y"
    if word.startswith(("hia", "hie", "hio", "hiu")):
        # "hielo", "hierba": the "i" is a consonant sound, so "y" stays.
        conjunction = "y"
    return f"{', '.join(rest)} {conjunction} {last}"


def join_and(lang: Lang, parts: list[str] | tuple[str, ...]) -> str:
    """Join items as ``a``, ``a and b`` or ``a, b, and c`` (Spanish: ``a, b y c``)."""
    if lang == "es":
        return join_es(parts)
    if len(parts) <= _PAIR:
        return " and ".join(parts)
    return ", ".join(parts[:-1]) + ", and " + parts[-1]
