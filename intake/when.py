"""Dates, clock times and time zones read from syllabus text.

Everything here is about turning the words after a due cue into a local
deadline: the :data:`DATE`, :data:`CLOCK` and :data:`ZONE` patterns,
:func:`clock` (conservative 12/24-hour reading), :func:`source_zone` and
:func:`convert` (named zones to the workspace zone), and :func:`deadline`,
which returns ``(due, note)`` and leaves ``due`` empty whenever the source is
ambiguous. The ``NOTE_*`` strings are the reviewer notes shown beside a draft.
:mod:`intake.documents` re-exports these names for existing importers.

Spanish is read by the same patterns: ``29 de noviembre de 2026``, ``lunes 7 de
diciembre``, ``a las 23:59``, ``11:59 p. m.``, ``antes de las 9 de la mañana``,
``medianoche`` and ``mediodía``. A Spanish zone name (``hora del este``,
``hora de Madrid``) marks a time as zoned but is never converted, because such
names differ between countries; the student converts it. A numeric date such as
``07/12/2026`` is month-first unless the caller says the document is Spanish
(``day_first=True``; see :mod:`intake.language`), in which case it is day-first
and the reviewer note says so. Every new quantifier is bounded, so the patterns
stay linear in the input.
"""

import re
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

from dateutil.parser import parse

MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?"
    r"|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
# Spanish month names, full names before abbreviations. They have no accents to
# lose ("setiembre" is a variant spelling).
MES = (
    r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre"
    r"|octubre|noviembre|diciembre"
    r"|ene|feb|mar|abr|may|jun|jul|ago|sept?|set|oct|nov|dic)\b"
)
MONTH_NUMBERS_ES = {
    name: number
    for number, names in enumerate(
        [
            ("enero", "ene"),
            ("febrero", "feb"),
            ("marzo", "mar"),
            ("abril", "abr"),
            ("mayo", "may"),
            ("junio", "jun"),
            ("julio", "jul"),
            ("agosto", "ago"),
            ("septiembre", "setiembre", "sep", "sept", "set"),
            ("octubre", "oct"),
            ("noviembre", "nov"),
            ("diciembre", "dic"),
        ],
        1,
    )
    for name in names
}
DATE = re.compile(
    rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}"
    rf"|{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?"
    # "29 November 2026": the year is required so "Lab 3 Mar 12" keeps March 12.
    rf"|\d{{1,2}}(?:st|nd|rd|th)?[ \t]+{MONTH}\.?,?\s+\d{{4}}"
    # "29 de noviembre de 2026" and "29 de noviembre": "de" makes the month
    # unmistakable, so the year is optional (suggest.py supplies one). Without
    # "de" the year is required, as for English.
    rf"|\d{{1,2}}[º°]?[ \t]{{1,3}}de[ \t]{{1,3}}{MES}\.?"
    rf"(?:[ \t]{{1,3}}(?:del?[ \t]{{1,3}})?\d{{4}})?"
    rf"|\d{{1,2}}[º°]?[ \t]{{1,3}}{MES}\.?,?[ \t]{{1,3}}\d{{4}})(?![\dA-SU-Z])",
    re.IGNORECASE,
)
# The parts of a Spanish date, read from a whole DATE match.
SPANISH_DAY = re.compile(
    rf"(?P<day>\d{{1,2}})[º°]?[ \t]{{1,3}}(?:de[ \t]{{1,3}})?(?P<month>{MES})\.?,?"
    r"(?:[ \t]{1,3}(?:del?[ \t]{1,3})?(?P<year>\d{4}))?",
    re.IGNORECASE,
)
# A numeric date with a two-digit year ("11/29/26"), which DATE does not read.
SHORT_YEAR_DATE = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2}(?![\d/])")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# One clock time: "noon", "midnight", "5 PM", "11:59 p.m.", "12:00 noon" or a
# bare "17:00". Spanish adds "medianoche", "mediodía", "23:59 h" (a suffix only
# after minutes) and a day period: "9 de la mañana", "3 de la tarde". Groups
# are interpreted by clock().
TIME = (
    r"(?:(?P<word>noon|midnight|medianoche|mediod[ií]a)"
    r"|(?P<hour>\d{1,2})"
    r"(?::(?P<minute>[0-5]\d)(?:[ \t]{0,3}(?:horas|hrs?|hs|h)\b\.?)?)?"
    r"(?:\s*(?P<meridiem>[ap])\.?\s?m\b\.?|\s*(?P<noon>noon)\b"
    r"|[ \t]{1,3}de[ \t]{1,3}la[ \t]{1,3}(?P<part>ma[ñn]ana|madrugada|tarde|noche)\b)?)"
)
# The words before a Spanish time: "a las 23:59", "antes de las 9", "hasta las
# 23:59", "a más tardar a las 17:00", "a la medianoche", "al mediodía", "antes
# del mediodía". ``es`` is set when one is present (an hour then needs no
# minutes: "a las 17").
ES_CUE = (
    r"(?P<es>(?:a|antes[ \t]{1,3}de|hasta|para)[ \t]{1,3}las?"
    r"|a[ \t]{1,3}m[aá]s[ \t]{1,3}tardar(?:[ \t]{1,3}(?:a|para)[ \t]{1,3}las?)?"
    r"|al|antes[ \t]{1,3}del)\b"
)
# A time right after the date: "Nov 29, 2026 at 5 PM", "2026-11-29T16:30".
CLOCK = re.compile(
    rf"^[\s,]*(?:T|@|(?:at|by|before)\b|{ES_CUE})?\s*{TIME}(?![\w:])", re.IGNORECASE
)
# Abbreviations are case-sensitive, so "et al." is not Eastern Time; only the
# spelled-out names ignore case. ``(?-i:...)`` and ``(?i:...)`` scope the flag
# whatever the enclosing pattern uses. Spanish names ("(hora del este)", "hora
# central", "horario estándar del Pacífico", "hora de la Ciudad de México",
# "hora peninsular") mark a zoned time. They are never converted: "hora del
# centro" is US Central in Texas and a zone with no daylight saving in Mexico,
# so the student converts them (see source_zone).
ZONE = (
    r"\(?\s*(?:(?-i:(?:UTC|GMT)(?:\s*[+-]\d{1,2}(?::?\d{2})?)?|Z|[ECMP][DS]?T)"
    r"|(?i:(?:Eastern|Central|Mountain|Pacific)(?:\s+(?:Standard|Daylight))?"
    r"(?:\s+Time)?)"
    r"|(?i:(?:hora|horario|tiempo)[ \t]{1,3}(?:est[aá]ndar[ \t]{1,3})?"
    r"(?:de(?:l|[ \t]{1,3}la)?[ \t]{1,3})?"
    r"(?:este|oriental|centro|central|monta[ñn]a|pac[ií]fico"
    r"|costa[ \t]{1,3}(?:este|oeste)))"
    r"|(?i:hora[ \t]{1,3}(?:peninsular|(?:de[ \t]{1,3}(?:la[ \t]{1,3})?)?"
    r"(?:madrid|m[eé]xico|ciudad[ \t]{1,3}de[ \t]{1,3}m[eé]xico|bogot[aá]"
    r"|colombia|lima|per[uú]|santiago|chile|buenos[ \t]{1,3}aires|argentina"
    r"|espa[ñn]a|venezuela|nueva[ \t]{1,3}york)))"
    r")\b\)?|[+-]\d{2}:?\d{2}"
)
# "5 PM ET" and "5 PM, Eastern" both name a zone.
ZONE_SUFFIX = re.compile(rf"[\s,]*(?:{ZONE})")
WEEKDAY = r"(?:Mon|Tues?|Wed(?:nes)?|Thu(?:rs?)?|Fri|Sat(?:ur)?|Sun)(?:day)?\.?"
# Spanish weekdays with or without accents, full and abbreviated (before a date).
WEEKDAY_ES = (
    r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo"
    r"|lun|mar|mi[eé]|jue|vie|s[aá]b|dom)\.?"
)
WEEKDAY_ES_FULL = r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)"
# A time right before the date: "11:59 PM on Nov 29", "by noon on Monday, ...",
# "a las 23:59 del lunes 7 de diciembre".
CLOCK_BEFORE = re.compile(
    rf"(?:^|[\s(])(?:at\s+|by\s+|{ES_CUE}[ \t]{{0,3}})?{TIME}"
    rf"(?P<zone>[\s,]*(?:{ZONE}))?"
    rf"[\s,]*(?:(?:on|el|del|de)\s+)?(?:(?:{WEEKDAY}|{WEEKDAY_ES}),?\s+)?$",
    re.IGNORECASE,
)
# A relative date right after a due cue: "due next Friday", "due tomorrow";
# "el próximo viernes", "este lunes", "mañana", "la semana 3".
RELATIVE = re.compile(
    rf"(?:(?:next|this|on)\s+)?{WEEKDAY}(?!\w)|(?:tomorrow|tonight|today)\b"
    rf"|(?:(?:el|este|esta)[ \t]{{1,3}})?(?:pr[oó]xim[oa][ \t]{{1,3}})?"
    rf"{WEEKDAY_ES_FULL}(?!\w)"
    r"|(?:ma[ñn]ana|hoy|esta[ \t]{1,3}noche)\b"
    r"|(?:la[ \t]{1,3})?semana[ \t]{1,3}\d{1,2}\b",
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
# Upper-cased starts of the Spanish zone names matched by ZONE.
SPANISH_ZONE_STARTS = ("HORA ", "HORARIO ", "TIEMPO ")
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
# "noche" is evening from this hour ("9 de la noche"), after midnight below it.
EVENING_FROM = 6
NOON_WORDS = frozenset({"noon", "mediodia", "mediodía"})
# English month abbreviations for the day-first note (locale independent).
MONTH_ABBREVIATIONS = (
    *("Jan", "Feb", "Mar", "Apr", "May", "Jun"),
    *("Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
)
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
NOTE_VERIFY = "Verify the deadline in the selected time zone."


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
        return (NOON, 0) if word in NOON_WORDS else NOTE_MIDNIGHT
    hour, minute = int(match["hour"]), int(match["minute"] or 0)
    if match["part"]:
        return day_period(hour, minute, match["part"].lower())
    half = "n" if match["noon"] else (match["meridiem"] or "").lower()
    if half:
        return twelve_hour(hour, minute, half)
    if match["es"] and match["minute"] is None:
        # After "a las" a bare hour is a time ("a las 17"), not a stray number,
        # but never an AM/PM guess, even after an ISO date: "a las 5" is blank.
        return twenty_four_hour(match["hour"], "00", iso=False)
    return twenty_four_hour(match["hour"], match["minute"], iso)


def day_period(hour: int, minute: int, period: str) -> tuple[int, int] | str:
    """Convert ``9 de la mañana`` style times, where the period gives AM or PM.

    ``mañana`` and ``madrugada`` are AM and ``tarde`` is PM. ``noche`` is PM
    from 6 to 11. Around midnight it names the night of the stated date, which
    ends the next calendar day, so ``12 de la noche`` (any minute) is left
    for review like "midnight" and ``1`` to ``5 de la noche`` has no clear AM
    or PM.

    Returns:
        ``(hour, minute)``, :data:`NOTE_MIDNIGHT`, :data:`NOTE_MERIDIEM` or
        :data:`NOTE_MISSING`.
    """
    if period == "tarde":
        half = "p"
    elif period != "noche":
        half = "a"
    elif hour == HOURS_PER_HALF_DAY:
        return NOTE_MIDNIGHT
    elif hour < EVENING_FROM:
        return NOTE_MERIDIEM
    else:
        half = "p"
    return twelve_hour(hour, minute, half)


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
    if name.startswith(SPANISH_ZONE_STARTS):
        # "hora del centro" differs between countries (and daylight saving), so
        # a Spanish zone name is never converted.
        return None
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


def day_first_note(day: int, month: int) -> str:
    """Return the reviewer note for a numeric date read day-first."""
    return (
        f"Read as {day} {MONTH_ABBREVIATIONS[month - 1]} (day/month) "
        "because the document is in Spanish."
    )


def date_order(text: str, day_first: bool) -> tuple[bool, str]:
    """Decide whether the order of a numeric date is known, and what to tell.

    Names (``Nov 29``, ``29 de noviembre``) and ISO dates have one order, so
    they always pass. For ``a/b/yyyy``:

    * month-first (the default): if both numbers could be a month the order is
      ambiguous; otherwise the date parser's usual reading stands.
    * day-first (a Spanish document): ``a`` is the day and ``b`` the month. A
      ``b`` above 12 cannot be a month, so the writer did not use this order
      and nothing is guessed. If ``a`` could also be a month the reading is
      still a choice, which the returned note states.

    Returns:
        ``(known, note)``: ``known`` is false when the date must stay blank,
        and ``note`` is then :data:`NOTE_AMBIGUOUS`; for a known date it is the
        day-first note, or ``""`` when no choice was made.
    """
    if "/" not in text:
        return True, ""
    first, second = (int(n) for n in text.split("/")[:2])
    both_months = first <= MONTHS_PER_YEAR and second <= MONTHS_PER_YEAR
    if not day_first:
        # 01/02/2027 could be January 2 or February 1.
        return (not both_months), (NOTE_AMBIGUOUS if both_months else "")
    if second > MONTHS_PER_YEAR:
        return False, NOTE_AMBIGUOUS
    return True, day_first_note(first, second) if both_months else ""


def read_day(text: str, day_first: bool) -> date | None:
    """Read the calendar date of a whole :data:`DATE` match, or ``None``.

    Spanish names are read here (``dateutil`` knows only English), a slash date
    follows ``day_first``, and everything else goes to ``dateutil`` as before.
    ``None`` means the date does not exist (``31 de febrero``) or has no year.
    """
    spanish = SPANISH_DAY.fullmatch(text)
    try:
        if spanish and spanish["year"]:
            month = MONTH_NUMBERS_ES[spanish["month"].casefold()]
            return date(int(spanish["year"]), month, int(spanish["day"]))
        if day_first and "/" in text:
            day, month, year = (int(n) for n in text.split("/"))
            return date(year, month, day)
        return parse(text).date()
    except (ValueError, OverflowError):
        return None


def deadline(
    tail: str, workspace: ZoneInfo | None = None, *, day_first: bool = False
) -> tuple[str, str]:
    """Infer a local deadline from the text that follows a due cue.

    Args:
        tail: Text after the due cue (or the whole excerpt).
        workspace: The student's zone. A deadline in a named source zone is
            converted to it; without it, such deadlines are left for review.
        day_first: Read ``07/12/2026`` as 7 December. Pass ``True`` only for a
            Spanish document (see :func:`intake.language.reads_day_first`); the
            default keeps the month-first reading and its "ambiguous" note.

    Returns:
        ``(due, note)`` where ``due`` is ``""`` unless exactly one dated,
        timed, unambiguous deadline is present.
    """
    dates = list(DATE.finditer(tail))
    if len(dates) != 1:
        return "", undated_note(dates, tail)
    found = dates[0]
    after = tail[found.end() :]
    following = CLOCK.match(after)
    before = None if following else CLOCK_BEFORE.search(tail[: found.start()])
    match = following or before
    known, order = date_order(found[0], day_first)
    suffix = ZONE_SUFFIX.match(after[following.end() :] if following else after)
    named = before["zone"] if before and before["zone"] else suffix and suffix[0]
    when: tuple[int, int] | str = NOTE_MISSING
    if named and workspace is None:
        when = NOTE_ZONED
    elif not known:
        when = order
    elif match and re.search(r"\d{4}", found[0]):
        when = clock(match, bool(ISO_DATE.fullmatch(found[0])))
    if isinstance(when, str):
        return "", when
    day = read_day(found[0], day_first)
    if day is None:
        return "", NOTE_MISSING
    due = datetime.combine(day, time(when[0], when[1]))
    if named and workspace is not None:
        converted = convert(due, named, workspace)
        if converted is None:
            return "", NOTE_ZONED
        note = (
            f"Converted from {named.strip(' ,()')} to {workspace.key}. "
            "Verify the deadline."
        )
        return converted.isoformat(timespec="minutes"), f"{order} {note}".strip()
    return due.isoformat(timespec="minutes"), f"{order} {NOTE_VERIFY}".strip()
