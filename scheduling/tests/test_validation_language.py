"""Request validation (HTTP 422) messages speak the request's language.

Pydantic words its own problems in English. Spanish requests get a calm,
specific sentence for the common kinds (missing, wrong type, out of range, too
long, not allowed), with the problem's number kept; every other kind gets a
plain "Valor no válido". English responses stay byte-for-byte what Pydantic
wrote, and the structure (``type``, ``loc``, ``input``) is never altered.
"""

import unittest
from string import Formatter
from typing import Any

import httpx2
from fastapi.testclient import TestClient

from scheduling.api import CSRF_HEADER, CSRF_VALUE, app
from scheduling.texts_validation import VALIDATION, localize_problem

SPANISH = {"X-Chat-Language": "es-MX", CSRF_HEADER: CSRF_VALUE}
ENGLISH = {"X-Chat-Language": "en-US", CSRF_HEADER: CSRF_VALUE}
PLAIN = {CSRF_HEADER: CSRF_VALUE}
LONG_ID = "x" * 65
# (request body, the Pydantic type, English text, Spanish text)
CASES: tuple[tuple[str, object, str, str, str], ...] = (
    (
        "/api/scheduling/reminders",
        {},
        "missing",
        "Field required",
        "Este dato es obligatorio",
    ),
    (
        "/api/scheduling/reminders",
        {"minutes": "soon"},
        "int_parsing",
        "Input should be a valid integer, unable to parse string as an integer",
        "Escribe un número entero",
    ),
    (
        "/api/scheduling/reminders",
        {"minutes": 5, "revision": -1},
        "greater_than_equal",
        "Input should be greater than or equal to 0",
        "Debe ser 0 o más",
    ),
    (
        "/api/scheduling/reminders",
        {"minutes": 5, "color": "red"},
        "extra_forbidden",
        "Extra inputs are not permitted",
        "Este dato no se admite",
    ),
    (
        "/api/scheduling/pace/apply",
        {
            "tasks": [
                {
                    "task_id": LONG_ID,
                    "from_minutes": 1,
                    "to_minutes": 2,
                    "revision": 1,
                }
            ]
        },
        "string_too_long",
        "String should have at most 64 characters",
        "Usa 64 caracteres como máximo",
    ),
    (
        "/api/scheduling/pace/apply",
        {
            "tasks": [
                {"task_id": "a", "from_minutes": 99999, "to_minutes": 2, "revision": 1}
            ]
        },
        "less_than_equal",
        "Input should be less than or equal to 20160",
        "Debe ser 20160 o menos",
    ),
    (
        "/api/scheduling/pace/apply",
        {"tasks": []},
        "too_short",
        "List should have at least 1 item after validation, not 0",
        "Agrega al menos 1 elemento",
    ),
)


def problems(response: httpx2.Response) -> list[dict[str, Any]]:
    """The 422 body's problem list."""
    assert response.status_code == 422, response.text
    detail: list[dict[str, Any]] = response.json()["detail"]
    return detail


class ValidationLanguageTests(unittest.TestCase):
    """The same bad request, answered in Spanish, in English and with no header."""

    def setUp(self) -> None:
        """Open a client on the scheduling app."""
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def send(self, path: str, body: object, headers: dict[str, str]) -> httpx2.Response:
        """PUT or POST the body the way the case's route expects."""
        method = "PUT" if path.endswith("reminders") else "POST"
        return self.client.request(method, path, json=body, headers=headers)

    def test_common_problems_read_in_spanish(self) -> None:
        """Each common kind has its own calm Spanish sentence."""
        for path, body, kind, _, spanish in CASES:
            with self.subTest(kind=kind, path=path):
                found = problems(self.send(path, body, SPANISH))
                self.assertEqual(found[0]["type"], kind)
                self.assertEqual(found[0]["msg"], spanish)

    def test_english_is_exactly_what_pydantic_wrote(self) -> None:
        """English, an unknown language and no header all keep Pydantic's text."""
        for path, body, kind, english, _ in CASES:
            for headers in (ENGLISH, PLAIN):
                with self.subTest(kind=kind, headers=sorted(headers)):
                    found = problems(self.send(path, body, headers))
                    self.assertEqual(found[0]["type"], kind)
                    self.assertEqual(found[0]["msg"], english)

    def test_structure_is_untouched(self) -> None:
        """Only ``msg`` changes: ``loc`` and ``type`` match the English answer."""
        path, body = CASES[4][0], CASES[4][1]
        spanish = problems(self.send(path, body, SPANISH))
        english = problems(self.send(path, body, ENGLISH))

        def structure(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [{k: v for k, v in p.items() if k != "msg"} for p in found]

        self.assertEqual(structure(spanish), structure(english))
        self.assertEqual(spanish[0]["loc"], ["body", "tasks", 0, "task_id"])

    def test_unmapped_kinds_say_a_plain_value_is_invalid(self) -> None:
        """A kind with no sentence falls back to a short, calm one."""
        odd = {"type": "url_parsing", "loc": ["body", "x"], "msg": "Bad URL"}
        self.assertEqual(localize_problem("es", odd)["msg"], "Valor no válido")
        self.assertEqual(localize_problem("en", odd), odd)
        # The app's own validator messages are already written for the student.
        own = {"type": "value_error", "loc": ["body"], "msg": "Value error, Mío"}
        self.assertEqual(localize_problem("es", own), own)
        # A limit with no number in its context is still a calm sentence.
        bare = {"type": "less_than", "loc": ["body"], "msg": "x", "ctx": {}}
        self.assertEqual(localize_problem("es", bare)["msg"], "Valor no válido")
        one = {"type": "too_long", "loc": ["b"], "msg": "x", "ctx": {"max_length": 1}}
        self.assertEqual(
            localize_problem("es", one)["msg"], "Se permite 1 elemento como máximo"
        )
        half = {"type": "less_than", "loc": ["b"], "msg": "x", "ctx": {"lt": 0.5}}
        self.assertEqual(localize_problem("es", half)["msg"], "Debe ser menor que 0,5")

    def test_catalog_languages_share_placeholders(self) -> None:
        """Both languages of every key exist."""
        self.assertEqual(set(VALIDATION.en), set(VALIDATION.es))
        for key, english in VALIDATION.en.items():
            self.assertEqual(
                {n for _, n, _, _ in Formatter().parse(english) if n},
                {n for _, n, _, _ in Formatter().parse(VALIDATION.es[key]) if n},
                key,
            )


if __name__ == "__main__":
    unittest.main()
