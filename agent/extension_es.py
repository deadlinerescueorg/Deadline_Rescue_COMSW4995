"""How the extension-email fact check reads Spanish.

:func:`agent.extension.check_paragraph` accepts a model paragraph only if
every name, date, time and duration in it is one of the server's facts. For an
English email it uses English patterns; for a Spanish one it uses these, which
mirror them: Spanish month and weekday names (with or without accents, full or
abbreviated), ``25 de noviembre de 2026`` dates, 24-hour and ``a. m.``/``p. m.``
times, decimal commas, number words up to ninety-nine and day, week and month
spans. Everything is case-insensitive, because Spanish writes names in lower
case.

The module is pure patterns and tables; it imports nothing from the agent.
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

_HOUR = 60
_WEEK = 7
_EPSILON = 1e-6

MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)
WEEKDAYS = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)

_MONTH = (
    r"(?:ene(?:ro)?|feb(?:rero)?|mar(?:zo)?|abr(?:il)?|may(?:o)?|jun(?:io)?|"
    r"jul(?:io)?|ago(?:sto)?|sep(?:t(?:iembre)?)?|oct(?:ubre)?|nov(?:iembre)?|"
    r"dic(?:iembre)?)"
)
_WEEKDAY = (
    r"(?:lun(?:es)?|mar(?:tes)?|mi[eé](?:rcoles)?|jue(?:ves)?|vie(?:rnes)?|"
    r"s[aá]b(?:ado)?|dom(?:ingo)?)"
)
# Dates, times and weekdays the server did not supply.
DATE_LIKE = re.compile(
    rf"\b\d{{1,2}}(?:\s+de)?\s+{_MONTH}\b|\b{_MONTH}\.?\s+\d{{1,2}}\b|"
    r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b\d{4}-\d{2}-\d{2}\b|"
    r"\b\d{1,2}:\d{2}\b|\b\d{1,2}\s?[ap]\.?\s?m\.?(?!\w)|"
    rf"\b{_WEEKDAY}\b|\b(?:19|20)\d{{2}}\b|\b\d{{1,2}}(?:\.?[ºª]|ro|er|do|to)(?!\w)",
    re.IGNORECASE,
)

_UNITS = {
    "cero": 0,
    "un": 1,
    "uno": 1,
    "una": 1,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "seis": 6,
    "siete": 7,
    "ocho": 8,
    "nueve": 9,
    "diez": 10,
    "once": 11,
    "doce": 12,
    "trece": 13,
    "catorce": 14,
    "quince": 15,
    "dieciséis": 16,
    "dieciseis": 16,
    "diecisiete": 17,
    "dieciocho": 18,
    "diecinueve": 19,
    "veinte": 20,
    "veintiuno": 21,
    "veintiún": 21,
    "veintiun": 21,
    "veintiuna": 21,
    "veintidós": 22,
    "veintidos": 22,
    "veintitrés": 23,
    "veintitres": 23,
    "veinticuatro": 24,
    "veinticinco": 25,
    "veintiséis": 26,
    "veintiseis": 26,
    "veintisiete": 27,
    "veintiocho": 28,
    "veintinueve": 29,
}
_TENS = {
    "treinta": 30,
    "cuarenta": 40,
    "cincuenta": 50,
    "sesenta": 60,
    "setenta": 70,
    "ochenta": 80,
    "noventa": 90,
}
_WORDS = _UNITS | _TENS
_ONES = (
    "un",
    "uno",
    "una",
    "dos",
    "tres",
    "cuatro",
    "cinco",
    "seis",
    "siete",
    "ocho",
    "nueve",
)
# "treinta y cinco": compound words come first so a part is never read alone.
_COMPOUND = rf"(?:{'|'.join(_TENS)})\s+y\s+(?:{'|'.join(_ONES)})"
_NUMBER = rf"\d+(?:[.,]\d+)?|{_COMPOUND}|" + "|".join(
    sorted(_WORDS, key=len, reverse=True)
)
# A count of hours or minutes ("10 horas", "diez horas", "90 min"), and of
# days, weeks or months ("dos semanas", "3 días"), in digits or words.
QUANTITY = re.compile(
    rf"\b({_NUMBER})\s*(horas?|hrs?|h|minutos?|mins?|m)\b", re.IGNORECASE
)
SPAN = re.compile(
    rf"\b({_NUMBER})[\s-]*(d[ií]as?|semanas?|mes(?:es)?)\b", re.IGNORECASE
)
# "unos días", "un par de semanas": a length of time with no number to check.
VAGUE_SPAN = re.compile(
    r"\b(?:unos|unas|algunos|algunas|varios|varias|pocos|pocas|muchos|muchas|"
    r"cu[aá]ntos|un\s+par\s+de|par\s+de)\s+(?:[a-záéíóúñ]+\s+)?"
    r"(?:d[ií]as|semanas|meses)\b",
    re.IGNORECASE,
)

GREETING = re.compile(
    r"^\s*(?:(?:asunto|subject):.*|(?:estimad[oa]s?|querid[oa]s?|hola|dear|hi|"
    r"hello|buenos\s+d[ií]as|buenas\s+(?:tardes|noches))\b[^.!?]*[,:]?)\s*$",
    re.IGNORECASE,
)
SIGN_OFF = re.compile(
    r"^\s*(?:(?:gracias|muchas\s+gracias|saludos|un\s+saludo|atentamente|"
    r"cordialmente|respetuosamente|atte|cordiales\s+saludos|thank\s+you|"
    r"thanks)\b[^.!?]{0,30}[,.!]?|\[[^\]]{1,40}\]|tu\s+nombre|"
    r"nombre\s+del\s+estudiante)\s*$",
    re.IGNORECASE,
)


def _flexible(word: str) -> str:
    """A name as a pattern that also matches it without its accent."""
    return word.replace("é", "[eé]").replace("á", "[aá]")


def moment_patterns(moment: datetime, timezone: str) -> tuple[re.Pattern[str], ...]:
    """Regexes for one instant as Spanish writes it: (date and time, date alone).

    The weekday is optional but, when present, must be this day's. The month
    may be full or abbreviated, ``de`` and the year are optional, and the time
    may read ``10:30``, ``10:30 h``, ``10 h`` (on the hour) or ``10:30 a. m.``,
    each with an optional ``a las`` and zone. A different day, hour or minute
    does not match, so it stays behind for the date check to reject.
    """
    local = moment.astimezone(ZoneInfo(timezone))
    weekday = WEEKDAYS[local.weekday()]
    month = MONTHS[local.month - 1]
    abbreviation = month[:3] + ("t?" if month == "septiembre" else "")
    names = f"{_flexible(weekday)}|{_flexible(weekday[:3])}"
    date = (
        rf"(?:(?:el\s+)?(?:{names})\.?,?\s+)?(?:el\s+)?0?{local.day}"
        rf"(?:\.?[ºª])?\s+(?:de\s+)?(?:{month}|{abbreviation})\.?"
        rf"(?:\s+(?:de\s+)?{local.year})?"
    )
    hours = r"(?:h|hs|hrs|horas)"
    if local.minute:
        clock24 = rf"0?{local.hour}:{local:%M}(?:\s?{hours})?"
        clock12 = rf"0?{local.hour % 12 or 12}:{local:%M}"
    else:
        clock24 = rf"0?{local.hour}(?::00\s?{hours}|:00|\s?{hours})"
        clock12 = rf"0?{local.hour % 12 or 12}(?::00)?"
    # "10:30 p. m." must not match through its "10:30": the whole clock agrees.
    clock24 += r"(?!\s?[ap]\.?\s?m\b)"
    letter = local.strftime("%p")[0].lower()
    clock12 += rf"\s?[{letter}{letter.upper()}]\.?\s?[mM]\.?"
    clock12 += r"(?:\s+de\s+la\s+(?:mañana|tarde|noche|madrugada))?"
    lead = r"(?:(?:(?:a|hasta|para|desde|antes\s+de)\s+)?las?\s+)?"
    time = rf",?\s+{lead}(?:{clock12}|{clock24})"
    zone = rf"(?:\s+{re.escape(local.strftime('%Z'))})?"
    return (
        re.compile(rf"\b{date}{time}{zone}(?!\w)", re.IGNORECASE),
        re.compile(rf"\b{date}(?!\w)", re.IGNORECASE),
    )


def weekday_pattern(days: set[int]) -> re.Pattern[str]:
    """Regex for a bare weekday name that is one of ``days`` (0 is Monday)."""
    names = "|".join(
        f"{_flexible(WEEKDAYS[d])}|{_flexible(WEEKDAYS[d][:3])}" for d in sorted(days)
    )
    return re.compile(rf"\b(?:{names})\b\.?", re.IGNORECASE)


def durations_ok(text: str, figures: list[int]) -> bool:
    """Whether every hours or minutes count in ``text`` matches a fact.

    ``figures`` are the facts' durations in minutes. A count of minutes must
    equal a figure or the minutes part of one (``30 min`` of 1 h 30 min); a
    count of hours must equal a figure's whole hours or the whole figure
    (``1,5 horas`` for 90 minutes). The unit decides: ``noventa horas`` is not
    ``noventa minutos``.
    """
    for number, unit in QUANTITY.findall(text):
        try:
            value = float(digits(number))
        except ValueError:
            return False
        if unit.lower().startswith("h"):
            allowed = [*(f // _HOUR for f in figures), *(f / _HOUR for f in figures)]
        else:
            allowed = [*figures, *(f % _HOUR for f in figures)]
        if not any(abs(value - known) < _EPSILON for known in allowed):
            return False
    return True


def spans_ok(text: str, gap_days: int | None) -> bool:
    """Whether every day, week or month count in ``text`` is the real gap.

    ``gap_days`` is the length of the extension (None when no new deadline
    was found, so no span may be named). Days must equal it, weeks must be
    exactly it, and a month is never the length of the extension.
    """
    for number, unit in SPAN.findall(text):
        try:
            value = float(digits(number))
        except ValueError:
            return False
        kind = unit.lower()[0]
        if gap_days is None or kind == "m":
            return False
        if abs(value * (_WEEK if kind == "s" else 1) - gap_days) >= _EPSILON:
            return False
    return True


def digits(figure: str) -> str:
    """A number written in words (up to ninety-nine) or with a decimal comma.

    ``"noventa"`` becomes ``"90"``, ``"treinta y cinco"`` ``"35"`` and
    ``"1,5"`` ``"1.5"``; anything else is returned unchanged.
    """
    text = figure.lower().strip()
    if re.fullmatch(r"\d+(?:[.,]\d+)?", text):
        return text.replace(",", ".")
    parts = [part for part in re.split(r"\s+y\s+|\s+", text) if part]
    if parts and all(part in _WORDS for part in parts):
        return str(sum(_WORDS[part] for part in parts))
    return figure
