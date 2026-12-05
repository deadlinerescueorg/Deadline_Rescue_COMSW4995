"""English and Spanish wording of the review notes shown beside each draft.

Every note a reader (the rules in ``documents``/``when``/``suggest``, or the
grounded model path in ``assisted``) can attach to a draft lives here, in one
:class:`~scheduling.catalog.Catalog`. The readers build their English notes
from ``NOTES.en``, so English is the original wording byte for byte and the
parsers stay language-free (they run in a sandboxed child process and their
output is also scored by the offline evaluation, which is English only).

The parse routes call :func:`localize_note` once, on the way out, with the
request's language (``X-Chat-Language``, see :mod:`scheduling.language`).
English is returned untouched. Spanish finds each known English sentence in
the note and renders its Spanish template, translating only the fields that
are words: month names, the order of a numeric date and the reason a year was
suggested. Zone names and numbers pass through. Text that matches no template
is left as it is, so a new English note is never lost, only untranslated until
it is added here (a test checks every note).
"""

import re
from collections.abc import Callable
from typing import Final

from scheduling.catalog import Catalog, Lang

_EN: Final[dict[str, str]] = {
    "missing": "Enter the full deadline, including its local time.",
    "multiple": "Multiple dates found. Check the source before choosing a deadline.",
    "zoned": (
        "Source specifies a time zone. "
        "Convert to the workspace time zone before confirming."
    ),
    "ambiguous": (
        "Numeric date order is ambiguous. Check the source before choosing a deadline."
    ),
    "meridiem": (
        "The source time has no AM or PM. Check the source and enter the full time."
    ),
    "midnight": (
        "“Midnight” (12 AM) can mean the start or end of the day. "
        "Check the source before choosing a deadline."
    ),
    "short_year": (
        "The date has a two-digit year. Enter the full deadline with a four-digit year."
    ),
    "verify": "Verify the deadline in the selected time zone.",
    "converted": "Converted from {source} to {zone}. Verify the deadline.",
    "day_first": (
        "Read as {day} {month} (day/month) because the document is in Spanish."
    ),
    "suggested": (
        "The source gives no year. We suggest {when}, based on {basis}. "
        "Use it only if it looks right."
    ),
    "numeric": " Numeric dates were read as {order}.",
    "basis_nearby": "other dates in this document",
    "basis_upload": "the date you uploaded this",
    "basis_term": "the {term} {year} term",
    "effort": "Effort estimate taken from the source. Check it before confirming.",
    "truncated": (
        "Only the first {limit} assignments were drafted. "
        "Upload the rest as a separate section."
    ),
    "title": "The assistant worded this title; check it against the source.",
}

_ES: Final[dict[str, str]] = {
    "missing": "Escribe la fecha límite completa, con su hora local.",
    "multiple": (
        "Se encontraron varias fechas. Revisa la fuente antes de elegir una "
        "fecha límite."
    ),
    "zoned": (
        "La fuente indica una zona horaria. "
        "Conviértela a la zona horaria de tu espacio antes de confirmar."
    ),
    "ambiguous": (
        "El orden de la fecha numérica es ambiguo. Revisa la fuente antes de "
        "elegir una fecha límite."
    ),
    "meridiem": (
        "La hora de la fuente no indica AM ni PM. "
        "Revisa la fuente y escribe la hora completa."
    ),
    "midnight": (
        "“Medianoche” (12 AM) puede ser el inicio o el final del día. "
        "Revisa la fuente antes de elegir una fecha límite."
    ),
    "short_year": (
        "La fecha tiene un año de dos dígitos. "
        "Escribe la fecha límite completa con un año de cuatro dígitos."
    ),
    "verify": "Verifica la fecha límite en la zona horaria seleccionada.",
    "converted": "Convertida de {source} a {zone}. Verifica la fecha límite.",
    "day_first": (
        "Se leyó como {day} {month} (día/mes) porque el documento está en español."
    ),
    "suggested": (
        "La fuente no indica el año. Sugerimos {when}, según {basis}. "
        "Úsalo solo si te parece correcto."
    ),
    "numeric": " Las fechas numéricas se leyeron como {order}.",
    "basis_nearby": "otras fechas de este documento",
    "basis_upload": "la fecha en que subiste este documento",
    "basis_term": "el periodo de {term} de {year}",
    "effort": (
        "La estimación de esfuerzo viene de la fuente. Revísala antes de confirmar."
    ),
    "truncated": (
        "Solo se redactaron las primeras {limit} tareas. "
        "Sube el resto como una sección aparte."
    ),
    "title": "El asistente redactó este título; compáralo con la fuente.",
}

NOTES: Final = Catalog(_EN, _ES)

# What each ``{field}`` looks like in English text.
_FIELD_SHAPES: Final = {
    # A zone name matched across a line break ("Eastern\nTime") keeps it.
    "source": r"[\s\S]+?",
    "zone": r"[\w/+\-]+",
    "day": r"\d{1,2}",
    "month": r"[A-Z][a-z]{2}",
    "when": r"[A-Z][a-z]{2} \d{1,2}, \d{4}",
    "basis": r".+?",
    "order": r"(?:month/day|day/month)",
    "limit": r"\d+",
    "term": r"[A-Za-z]+",
    "year": r"\d{4}",
}
_MONTH_ABBREVIATIONS: Final = (
    *("Jan", "Feb", "Mar", "Apr", "May", "Jun"),
    *("Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
)
# The short forms ``scheduling.wording`` uses ("sept" is the Latin-American
# one). Not imported from there: this module loads in the sandboxed parser's
# child process, which should not pull in the web framework.
_MONTHS_ES: Final = (
    *("ene", "feb", "mar", "abr", "may", "jun"),
    *("jul", "ago", "sept", "oct", "nov", "dic"),
)
_ORDERS_ES: Final = {"month/day": "mes/día", "day/month": "día/mes"}
_TERMS_ES: Final = {
    "fall": "otoño",
    "autumn": "otoño",
    "spring": "primavera",
    "summer": "verano",
}
_DATE: Final = re.compile(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})")


def _pattern(template: str) -> re.Pattern[str]:
    """Compile an English template into a regex that captures its fields."""
    pieces = re.split(r"\{(\w+)\}", template)
    # Even positions are literal text, odd ones are field names.
    body = "".join(
        f"(?P<{piece}>{_FIELD_SHAPES[piece]})" if index % 2 else re.escape(piece)
        for index, piece in enumerate(pieces)
    )
    return re.compile(body)


# Notes that stand alone as sentences in a draft's note, found by their
# English text. ``basis_*`` are fragments of "suggested" (see ``_basis_es``).
_SENTENCES: Final = tuple(
    (key, _pattern(_EN[key]))
    for key in (
        "converted",
        "day_first",
        "suggested",
        "numeric",
        "missing",
        "multiple",
        "zoned",
        "ambiguous",
        "meridiem",
        "midnight",
        "short_year",
        "verify",
        "effort",
        "truncated",
        "title",
    )
)
_BASIS_TERM: Final = _pattern(_EN["basis_term"])


def _month_es(abbreviation: str) -> str:
    """Name a month from its English three-letter form, in Spanish."""
    return _MONTHS_ES[_MONTH_ABBREVIATIONS.index(abbreviation)]


def _date_es(text: str) -> str:
    """Rewrite ``Nov 29, 2026`` as ``29 nov 2026``; other text is unchanged."""
    found = _DATE.fullmatch(text)
    if found is None:
        return text
    name, day, year = found.groups()
    return f"{day} {_month_es(name)} {year}"


def _basis_es(basis: str) -> str:
    """Translate why a year was suggested; unknown reasons are unchanged."""
    if basis == NOTES.en["basis_nearby"]:
        return NOTES.es["basis_nearby"]
    if basis == NOTES.en["basis_upload"]:
        return NOTES.es["basis_upload"]
    term = _BASIS_TERM.fullmatch(basis)
    if term is None:
        return basis
    name = _TERMS_ES.get(term["term"].lower(), term["term"])
    return NOTES.text("es", "basis_term", term=name, year=term["year"])


# How each field that is a word (rather than a name or a number) is spoken.
_FIELD_TRANSLATORS: Final[dict[str, Callable[[str], str]]] = {
    "when": _date_es,
    "month": _month_es,
    "order": lambda value: _ORDERS_ES.get(value, value),
    "basis": _basis_es,
}


def localize_note(note: str, lang: Lang) -> str:
    """Return a draft's review ``note`` in ``lang``.

    English (and any other value) is returned exactly as written. For Spanish,
    each known English sentence in the note is replaced by its Spanish text.
    """
    if lang != "es":
        return note
    for key, pattern in _SENTENCES:

        def render(found: re.Match[str], key: str = key) -> str:
            """Fill the Spanish template with the sentence's translated fields."""
            fields = {
                name: _FIELD_TRANSLATORS.get(name, str)(value)
                for name, value in found.groupdict().items()
            }
            return NOTES.text("es", key, **fields)

        note = pattern.sub(render, note)
    return note
