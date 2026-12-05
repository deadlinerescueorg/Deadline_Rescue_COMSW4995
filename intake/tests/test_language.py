"""Deterministic document-language detection (``intake.language``).

The detector decides whether a numeric date such as ``7/12`` is read
day-first, so its mistakes must be on the safe side: unsure means "not
Spanish", which keeps the month-first reading English documents always had.
"""

import time
import unittest

from intake.language import evidence, is_spanish

SPANISH = (
    "Curso: Estadística Aplicada\n"
    "Tarea 3 – fecha de entrega: 07/12/2026 a las 18:30\n"
    "Los estudiantes deben entregar las tareas por la plataforma.\n"
)
ENGLISH = (
    "Course: Applied Statistics\n"
    "Homework 3 is due 07/12/2026 at 6:30 PM on the course site.\n"
    "Late work is not accepted for this assignment.\n"
)


class DetectionTests(unittest.TestCase):
    """Spanish documents are recognised; English and unclear ones are not."""

    def test_a_spanish_syllabus_is_spanish(self) -> None:
        """Stopwords, course words and accents give a clear Spanish score."""
        self.assertTrue(is_spanish(SPANISH))

    def test_an_english_syllabus_is_not(self) -> None:
        """Ordinary English, with a numeric date, stays English."""
        self.assertFalse(is_spanish(ENGLISH))

    def test_a_short_spanish_line_is_enough(self) -> None:
        """One realistic deadline line carries enough Spanish words."""
        self.assertTrue(
            is_spanish("Tarea 3 – fecha de entrega: 07/12/2026 a las 18:30")
        )

    def test_empty_and_numeric_text_is_not_spanish(self) -> None:
        """No words, no evidence."""
        for text in ("", "   ", "07/12/2026 18:30", "| 1 | 2 |"):
            with self.subTest(text=text):
                self.assertFalse(is_spanish(text))

    def test_an_english_document_with_a_few_spanish_words_is_english(self) -> None:
        """A Spanish course title or two inside English prose does not flip it."""
        text = (
            "Course: Spanish 201 – Intermediate Spanish\n"
            "Tarea 1 (written homework) is due 07/12/2026 at 5 PM.\n"
            "Final composition – due Dec 14, 2026 at 11:59 PM.\n"
        )
        self.assertFalse(is_spanish(text))

    def test_a_balanced_bilingual_document_is_not_spanish(self) -> None:
        """When the evidence is mixed the answer is the conservative one."""
        text = (
            "Homework 1 is due on the date of the course.\n"
            "La tarea 1 es para el curso de la semana.\n"
        )
        self.assertFalse(is_spanish(text))

    def test_case_and_missing_accents_do_not_matter(self) -> None:
        """Upper case and accent-less spellings count the same."""
        self.assertTrue(
            is_spanish("TAREA 1 – ENTREGA EL MIERCOLES A LAS 11:59 DE LA NOCHE")
        )
        self.assertTrue(is_spanish("tarea 1 - fecha limite: el lunes de la semana 3"))

    def test_the_evidence_is_a_pair_of_counts(self) -> None:
        """``evidence`` returns ``(spanish, english)`` and is repeatable."""
        spanish, english = evidence(SPANISH)
        self.assertGreater(spanish, english)
        self.assertEqual(evidence(SPANISH), (spanish, english))

    def test_only_the_start_of_a_huge_document_is_scored_and_fast(self) -> None:
        """A multi-megabyte input is scored in bounded, linear time."""
        text = "la tarea de la semana " * 200_000
        started = time.perf_counter()
        self.assertTrue(is_spanish(text))
        self.assertLess(time.perf_counter() - started, 0.5)
