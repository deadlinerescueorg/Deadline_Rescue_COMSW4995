"""Calm, specific Spanish for the common request-validation (422) problems.

Pydantic words its own problems in English. For a Spanish request the 422
handler in ``scheduling.language`` rewrites each problem's ``msg`` with
:func:`localize_problem`; English requests keep Pydantic's exact text, so the
English entries below only document (and keep in step with) what Pydantic
says and are never sent. The problem's ``type``, ``loc`` and ``input`` are
never changed, so the UI can still name the field (it translates the field
names itself, see ``ui/src/i18n/*/api.js``).

Problems whose ``type`` is ``value_error`` come from this app's own
validators, which already write their message for the student, so they pass
through untouched. Any other kind with no sentence here reads "Valor no
válido".
"""

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Final

from .catalog import Catalog, Lang

_EN: Final[dict[str, str]] = {
    "missing": "Field required",
    "int": "Input should be a valid integer",
    "number": "Input should be a valid number",
    "text": "Input should be a valid string",
    "bool": "Input should be a valid boolean",
    "date": "Input should be a valid date",
    "time": "Input should be a valid time",
    "datetime": "Input should be a valid datetime",
    "shape": "Input has the wrong shape",
    "gt": "Input should be greater than {gt}",
    "ge": "Input should be greater than or equal to {ge}",
    "lt": "Input should be less than {lt}",
    "le": "Input should be less than or equal to {le}",
    "string_too_long": "String should have at most {max_length} characters",
    "string_too_short": "String should have at least {min_length} characters",
    "too_long": "List should have at most {max_length} items",
    "too_long_one": "List should have at most 1 item",
    "too_short": "List should have at least {min_length} items",
    "too_short_one": "List should have at least 1 item",
    "extra": "Extra inputs are not permitted",
    "pattern": "String should match the expected pattern",
    "choice": "Input should be one of the allowed values",
    "json": "Invalid JSON",
    "invalid": "Invalid value",
}

_ES: Final[dict[str, str]] = {
    "missing": "Este dato es obligatorio",
    "int": "Escribe un número entero",
    "number": "Escribe un número",
    "text": "Escribe texto",
    "bool": "Elige sí o no",
    "date": "Escribe una fecha válida",
    "time": "Escribe una hora válida",
    "datetime": "Escribe una fecha y hora válidas",
    "shape": "El formato de este dato no es el esperado",
    "gt": "Debe ser mayor que {gt}",
    "ge": "Debe ser {ge} o más",
    "lt": "Debe ser menor que {lt}",
    "le": "Debe ser {le} o menos",
    "string_too_long": "Usa {max_length} caracteres como máximo",
    "string_too_short": "Usa al menos {min_length} caracteres",
    "too_long": "Se permiten {max_length} elementos como máximo",
    "too_long_one": "Se permite 1 elemento como máximo",
    "too_short": "Agrega al menos {min_length} elementos",
    "too_short_one": "Agrega al menos 1 elemento",
    "extra": "Este dato no se admite",
    "pattern": "El formato de este dato no es válido",
    "choice": "Elige una de las opciones disponibles",
    "json": "El contenido enviado no es válido",
    "invalid": "Valor no válido",
}

VALIDATION: Final = Catalog(_EN, _ES)

# Pydantic problem type -> catalog key, for kinds that carry no number.
_PLAIN_KINDS: Final[Mapping[str, str]] = {
    "missing": "missing",
    **dict.fromkeys(("int_parsing", "int_type", "int_from_float"), "int"),
    **dict.fromkeys(
        ("float_parsing", "float_type", "decimal_parsing", "decimal_type"), "number"
    ),
    "string_type": "text",
    **dict.fromkeys(("bool_parsing", "bool_type"), "bool"),
    **dict.fromkeys(
        ("date_parsing", "date_type", "date_from_datetime_parsing"), "date"
    ),
    **dict.fromkeys(("time_parsing", "time_type"), "time"),
    **dict.fromkeys(
        ("datetime_parsing", "datetime_type", "datetime_from_date_parsing"), "datetime"
    ),
    **dict.fromkeys(
        ("list_type", "dict_type", "model_type", "model_attributes_type", "tuple_type"),
        "shape",
    ),
    "extra_forbidden": "extra",
    "string_pattern_mismatch": "pattern",
    **dict.fromkeys(("literal_error", "enum"), "choice"),
    "json_invalid": "json",
}
# Kinds that quote a limit from the problem's ``ctx``: type -> (key, ctx name).
_LIMIT_KINDS: Final[Mapping[str, tuple[str, str]]] = {
    "greater_than": ("gt", "gt"),
    "greater_than_equal": ("ge", "ge"),
    "less_than": ("lt", "lt"),
    "less_than_equal": ("le", "le"),
    "string_too_long": ("string_too_long", "max_length"),
    "string_too_short": ("string_too_short", "min_length"),
    "too_long": ("too_long", "max_length"),
    "too_short": ("too_short", "min_length"),
}


def _shown(number: object) -> str:
    """A limit as Spanish writes it: no trailing ``.0``, a comma for decimals."""
    if isinstance(number, float | Decimal):
        number = int(number) if number == int(number) else number
    return str(number).replace(".", ",")


def localize_problem(lang: Lang, problem: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``problem`` with its ``msg`` written in ``lang``.

    English, the app's own ``value_error`` messages and anything without
    a usable sentence keep their text. Only ``msg`` ever changes.
    """
    shown = dict(problem)
    kind = str(problem.get("type", ""))
    if lang != "es" or kind == "value_error":
        return shown
    context = problem.get("ctx") or {}
    if kind in _PLAIN_KINDS:
        key, fields = _PLAIN_KINDS[kind], {}
    elif kind in _LIMIT_KINDS and _LIMIT_KINDS[kind][1] in context:
        key, name = _LIMIT_KINDS[kind]
        limit = context[name]
        fields = {name: _shown(limit)}
        if key in {"too_long", "too_short"} and limit == 1:
            key += "_one"
    else:
        key, fields = "invalid", {}
    shown["msg"] = VALIDATION.text(lang, key, **fields)
    return shown
