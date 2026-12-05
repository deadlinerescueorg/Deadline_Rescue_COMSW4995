"""The review notes beside each draft speak the language the request asks for.

The parse routes write short notes ("Converted from ET to ...", "Numeric date
order is ambiguous ...") that the student reads under "Check details". With
``X-Chat-Language: es`` they come back in Spanish; in English, and with no
header, they are exactly the original text.
"""

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from string import Formatter
from unittest.mock import patch

from fastapi.testclient import TestClient

from evaluation.intake.make_pdfs import render
from intake import documents, suggest, when
from intake.api import app
from intake.assisted import NOTE_TITLE
from intake.documents import NOTE_EFFORT, NOTE_TRUNCATED
from intake.tests.inline_sandbox import use_inline_sandbox
from intake.texts_notes import NOTES, localize_note

BASE = "/api/intake"
CSRF = {"X-Requested-With": "deadline-rescue"}
ES = {**CSRF, "X-Chat-Language": "es"}
EN = {**CSRF, "X-Chat-Language": "en-US"}

# The original English wording, pinned so the catalog can never drift from it.
ENGLISH = {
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
    "effort": "Effort estimate taken from the source. Check it before confirming.",
    "title": "The assistant worded this title; check it against the source.",
}


def fields_of(template: str) -> set[str]:
    """Return the ``{placeholder}`` names a template uses."""
    return {name for _, name, _, _ in Formatter().parse(template) if name}


class CatalogTests(unittest.TestCase):
    """The catalog is complete, matched and faithful to the English text."""

    def test_both_languages_have_the_same_keys_and_fields(self) -> None:
        """Every note exists in both languages with the same ``{fields}``."""
        self.assertEqual(set(NOTES.en), set(NOTES.es))
        for key, template in NOTES.en.items():
            with self.subTest(key=key):
                self.assertEqual(fields_of(template), fields_of(NOTES.es[key]))

    def test_english_is_the_original_wording_byte_for_byte(self) -> None:
        """The English notes, and the constants the parsers use, are unchanged."""
        for key, text in ENGLISH.items():
            with self.subTest(key=key):
                self.assertEqual(NOTES.en[key], text)
        self.assertEqual(when.NOTE_MISSING, ENGLISH["missing"])
        self.assertEqual(when.NOTE_AMBIGUOUS, ENGLISH["ambiguous"])
        self.assertEqual(when.NOTE_ZONED, ENGLISH["zoned"])
        self.assertEqual(when.NOTE_MIDNIGHT, ENGLISH["midnight"])
        self.assertEqual(NOTE_EFFORT, ENGLISH["effort"])
        self.assertEqual(NOTE_TITLE, ENGLISH["title"])
        self.assertEqual(
            when.day_first_note(7, 12),
            "Read as 7 Dec (day/month) because the document is in Spanish.",
        )
        self.assertEqual(
            suggest.NOTE_SUGGESTED.format(when="Nov 29, 2026", basis="x"),
            "The source gives no year. We suggest Nov 29, 2026, based on x. "
            "Use it only if it looks right.",
        )
        self.assertEqual(
            NOTE_TRUNCATED,
            f"Only the first {documents.MAX_CANDIDATES} assignments were drafted. "
            "Upload the rest as a separate section.",
        )

    def test_english_is_returned_untouched(self) -> None:
        """Only Spanish changes a note."""
        note = (
            "Converted from ET to America/New_York. Verify the deadline. "
            f"{ENGLISH['effort']}"
        )
        self.assertEqual(localize_note(note, "en"), note)
        self.assertEqual(localize_note("Anything else.", "es"), "Anything else.")


class LocalizeTests(unittest.TestCase):
    """Each kind of note, alone and joined, in Spanish."""

    def test_a_converted_deadline_keeps_its_zones(self) -> None:
        """The source zone and the workspace zone survive translation."""
        note = "Converted from ET to America/New_York. Verify the deadline."
        self.assertEqual(
            localize_note(note, "es"),
            "Convertida de ET a America/New_York. Verifica la fecha límite.",
        )
        long_zone = (
            "Converted from Pacific Time (PT) to America/Argentina/Buenos_Aires. "
        )
        self.assertEqual(
            localize_note(long_zone + "Verify the deadline.", "es"),
            "Convertida de Pacific Time (PT) a America/Argentina/Buenos_Aires. "
            "Verifica la fecha límite.",
        )

    def test_a_zone_name_split_across_lines_is_still_translated(self) -> None:
        """A zone name broken over two lines ("Eastern", "Time") is one name."""
        note = "Converted from Eastern\nTime to America/New_York. Verify the deadline."
        self.assertEqual(
            localize_note(note, "es"),
            "Convertida de Eastern\nTime a America/New_York. Verifica la fecha límite.",
        )

    def test_the_day_first_note_names_the_month_in_spanish(self) -> None:
        """The note's "7 Dec (day/month)" reads "7 dic (día/mes)"."""
        self.assertEqual(
            localize_note(when.day_first_note(7, 12), "es"),
            "Se leyó como 7 dic (día/mes) porque el documento está en español.",
        )

    def test_the_suggested_year_note_translates_its_date_and_reason(self) -> None:
        """The suggested date and what it is based on are Spanish too."""
        for basis, spanish in (
            (suggest.BASIS_NEARBY, "otras fechas de este documento"),
            (suggest.BASIS_UPLOAD, "la fecha en que subiste este documento"),
            ("the Fall 2026 term", "el periodo de otoño de 2026"),
            ("the Spring 2027 term", "el periodo de primavera de 2027"),
        ):
            with self.subTest(basis=basis):
                note = suggest.NOTE_SUGGESTED.format(
                    when=suggest.long_date(date(2026, 11, 29)), basis=basis
                ) + suggest.NOTE_NUMERIC.format(order="day/month")
                self.assertEqual(
                    localize_note(note, "es"),
                    "La fuente no indica el año. Sugerimos 29 nov 2026, "
                    f"según {spanish}. Úsalo solo si te parece correcto. "
                    "Las fechas numéricas se leyeron como día/mes.",
                )

    def test_notes_joined_in_one_string_are_each_translated(self) -> None:
        """A draft's note is several sentences; none is left in English."""
        note = " ".join(
            (
                ENGLISH["ambiguous"],
                ENGLISH["effort"],
                NOTE_TRUNCATED,
                ENGLISH["title"],
            )
        )
        spanish = localize_note(note, "es")
        for fragment in ("Numeric", "Effort", "Only the first", "The assistant"):
            self.assertNotIn(fragment, spanish)
        self.assertIn(str(documents.MAX_CANDIDATES), spanish)

    def test_every_catalog_note_has_a_distinct_spanish_text(self) -> None:
        """No Spanish note is still English."""
        for key in ENGLISH:
            with self.subTest(key=key):
                self.assertNotEqual(NOTES.es[key], NOTES.en[key])
                self.assertEqual(localize_note(NOTES.en[key], "es"), NOTES.es[key])


class ParseRouteTests(unittest.TestCase):
    """The parse routes localize the notes of the drafts they return."""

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

    def note_for(self, text: str, headers: dict[str, str]) -> str:
        """Parse ``text`` and return the one draft's note."""
        response = self.client.post(
            f"{BASE}/parse/text",
            json={"text": text, "timezone": "America/New_York"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        [draft] = response.json()
        note: str = draft["note"]
        return note

    def test_the_demo_syllabus_note_is_spanish_in_spanish_mode(self) -> None:
        """The zone conversion the demo shows reads in Spanish."""
        text = (
            "COMS W4995\nProblem Set 3 due Thursday, December 10, 2026 at 5:00 PM ET. "
            "Expect about 4 hours.\n"
        )
        self.assertEqual(
            self.note_for(text, ES),
            "Convertida de ET a America/New_York. Verifica la fecha límite. "
            "La estimación de esfuerzo viene de la fuente. "
            "Revísala antes de confirmar.",
        )
        original = (
            "Converted from ET to America/New_York. Verify the deadline. "
            "Effort estimate taken from the source. Check it before confirming."
        )
        self.assertEqual(self.note_for(text, EN), original)
        self.assertEqual(self.note_for(text, CSRF), original)

    def test_an_ambiguous_numeric_date_is_explained_in_spanish(self) -> None:
        """The month/day ambiguity note, with its estimate note, is Spanish."""
        text = "Project 1 due 01/02/2027 at 11:59 PM. Expect about 3 hours.\n"
        self.assertEqual(
            self.note_for(text, ES),
            "El orden de la fecha numérica es ambiguo. Revisa la fuente antes de "
            "elegir una fecha límite. La estimación de esfuerzo viene de la fuente. "
            "Revísala antes de confirmar.",
        )
        self.assertIn("Numeric date order is ambiguous.", self.note_for(text, EN))

    def test_a_day_first_reading_is_explained_in_spanish(self) -> None:
        """A Spanish document read day-first says so in Spanish."""
        text = (
            "Tarea 1 fecha de entrega 07/12/2026 a las 11:59 PM. "
            "Esperamos unas 3 horas.\n"
        )
        note = self.note_for(text, ES)
        self.assertTrue(
            note.startswith("Se leyó como 7 dic (día/mes) porque el documento está"),
            note,
        )
        self.assertNotIn("Read as", note)
        self.assertIn(
            "Read as 7 Dec (day/month) because the document is in Spanish.",
            self.note_for(text, EN),
        )

    def test_a_suggested_year_is_explained_in_spanish(self) -> None:
        """The year suggestion, its date and its reason are Spanish."""
        with patch("intake.assisted.upload_date", new=lambda: date(2026, 11, 20)):
            text = "Fall 2026\nProject 2 due Nov 29\n"
            es = self.note_for(text, ES)
            en = self.note_for(text, EN)
        self.assertIn(
            "La fuente no indica el año. Sugerimos 29 nov 2026, según el periodo "
            "de otoño de 2026. Úsalo solo si te parece correcto.",
            es,
        )
        self.assertIn(
            "The source gives no year. We suggest Nov 29, 2026, based on the Fall "
            "2026 term. Use it only if it looks right.",
            en,
        )

    def test_the_pdf_route_localizes_too(self) -> None:
        """Uploaded PDFs use the same boundary as pasted text."""
        pdf = render(
            "COMS W4995\n"
            "Problem Set 3 due Thursday, December 10, 2026 at 5:00 PM ET.\n"
            "Expect about 4 hours."
        )
        response = self.client.post(
            f"{BASE}/parse/pdf",
            files={"file": ("syllabus.pdf", pdf, "application/pdf")},
            data={"timezone": "America/New_York"},
            headers=ES,
        )
        self.assertEqual(response.status_code, 200, response.text)
        [draft] = response.json()
        self.assertTrue(draft["note"].startswith("Convertida de ET a"), draft["note"])


if __name__ == "__main__":
    unittest.main()
