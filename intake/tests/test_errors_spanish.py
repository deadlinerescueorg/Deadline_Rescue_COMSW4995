"""Intake HTTP errors speak the language the request asks for.

Each request's ``X-Chat-Language`` (or, failing that, ``Accept-Language``)
picks Spanish or English. English responses must stay exactly the original
text, and Spanish ones must keep the numbers and carry no leftover English.
"""

import os
import tempfile
import unittest
from pathlib import Path
from string import Formatter
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx2 import Response

from intake import api
from intake.api import app
from intake.tests.inline_sandbox import use_inline_sandbox
from intake.texts_errors import INTAKE_ERRORS

BASE = "/api/intake"
CALENDAR = b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:a
DTSTART:20261124T150000Z
DTEND:20261124T160000Z
END:VEVENT
END:VCALENDAR
"""
NOT_FOUND = "Assignment not found."


def fields_of(template: str) -> set[str]:
    """Return the ``{placeholder}`` names a template uses."""
    return {name for _, name, _, _ in Formatter().parse(template) if name}


class SpanishErrorTests(unittest.TestCase):
    """Representative intake errors in both languages."""

    def setUp(self) -> None:
        """Point the API at a throwaway database."""
        use_inline_sandbox(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, DEADLINE_DB=str(Path(tmp.name) / "data.db"))
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def missing_task(self, headers: dict[str, str]) -> Response:
        """Delete an assignment that does not exist."""
        return self.client.delete(f"{BASE}/tasks/{uuid4()}", headers=headers)

    def upload(self, name: str, headers: dict[str, str]) -> Response:
        """Import a calendar file."""
        return self.client.post(
            BASE + "/calendar",
            data={"start": "2026-11-22", "timezone": "America/New_York"},
            files={"file": (name, CALENDAR)},
            headers=headers,
        )

    def test_not_found_in_spanish_and_english(self) -> None:
        """404 text follows the header; English is the original wording."""
        es = self.missing_task({"X-Chat-Language": "es"})
        self.assertEqual(es.status_code, 404)
        self.assertEqual(es.json()["detail"], "No encontramos esa tarea en tu espacio.")
        for headers in ({"X-Chat-Language": "en-US"}, {}):
            res = self.missing_task(headers)
            self.assertEqual(res.status_code, 404)
            self.assertEqual(res.json()["detail"], NOT_FOUND)

    def test_calendar_not_found(self) -> None:
        """The calendar 404 is localized."""
        res = self.client.delete(
            f"{BASE}/calendars/none.ics", headers={"X-Chat-Language": "es-MX"}
        )
        self.assertEqual(res.status_code, 404)
        self.assertEqual(
            res.json()["detail"], "No encontramos ese calendario en tu espacio."
        )
        plain = self.client.delete(f"{BASE}/calendars/none.ics")
        self.assertEqual(plain.json()["detail"], "Calendar not found.")

    def test_csrf_keeps_header_name_and_value(self) -> None:
        """The 403 names the header in both languages."""
        body = {"text": "Essay due Friday"}
        es = self.client.post(
            f"{BASE}/parse/text", json=body, headers={"X-Chat-Language": "es"}
        )
        self.assertEqual(es.status_code, 403)
        self.assertIn("X-Requested-With: deadline-rescue", es.json()["detail"])
        self.assertIn("Falta el encabezado", es.json()["detail"])
        self.assertNotIn("Send the", es.json()["detail"])
        en = self.client.post(f"{BASE}/parse/text", json=body)
        self.assertEqual(
            en.json()["detail"], "Send the X-Requested-With: deadline-rescue header."
        )

    def test_formatted_limit_keeps_its_number(self) -> None:
        """The calendar cap message carries the limit in both languages."""
        with patch.object(api, "MAX_CALENDARS", 2):
            for name in ("a.ics", "b.ics"):
                self.assertEqual(self.upload(name, {}).status_code, 200)
            es = self.upload("c.ics", {"X-Chat-Language": "es"})
            en = self.upload("c.ics", {"X-Chat-Language": "en-US"})
        self.assertEqual(es.status_code, 422)
        self.assertEqual(
            es.json()["detail"],
            "Tu espacio admite hasta 2 archivos de calendario. Elimina uno antes "
            "de importar otro.",
        )
        self.assertEqual(
            en.json()["detail"],
            "A workspace supports up to 2 calendar files. "
            "Delete one before importing another.",
        )

    def test_wrong_file_type_keeps_suffix(self) -> None:
        """A wrong-extension upload names the extension it wants."""
        res = self.client.post(
            f"{BASE}/parse/pdf",
            files={"file": ("notes.txt", b"hello")},
            headers={"X-Requested-With": "deadline-rescue", "X-Chat-Language": "es"},
        )
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["detail"], "Elige un archivo .pdf.")

    def test_accept_language_alone_and_override(self) -> None:
        """Accept-Language works alone; X-Chat-Language wins over it."""
        alone = self.missing_task({"Accept-Language": "es-MX,es;q=0.9,en;q=0.8"})
        self.assertEqual(
            alone.json()["detail"], "No encontramos esa tarea en tu espacio."
        )
        override = self.missing_task({"Accept-Language": "es", "X-Chat-Language": "en"})
        self.assertEqual(override.json()["detail"], NOT_FOUND)

    def test_catalog_languages_share_placeholders(self) -> None:
        """Every key exists in both languages with the same fields."""
        self.assertEqual(set(INTAKE_ERRORS.en), set(INTAKE_ERRORS.es))
        for key, english in INTAKE_ERRORS.en.items():
            self.assertEqual(fields_of(english), fields_of(INTAKE_ERRORS.es[key]), key)


if __name__ == "__main__":
    unittest.main()
