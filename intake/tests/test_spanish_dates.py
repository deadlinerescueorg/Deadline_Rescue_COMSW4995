"""Spanish dates, times and zones in ``intake.when``.

Pure unit tests of the date and clock patterns and of :func:`deadline` on
literal strings, plus the guarantee that English input reads exactly as before
and that every new pattern is linear in the text.
"""

import time
import unittest
from zoneinfo import ZoneInfo

from intake.when import (
    CLOCK,
    DATE,
    NOTE_AMBIGUOUS,
    NOTE_MERIDIEM,
    NOTE_MIDNIGHT,
    NOTE_MISSING,
    NOTE_VERIFY,
    NOTE_ZONED,
    RELATIVE,
    deadline,
)

DAY_FIRST_NOTE = "Read as 7 Dec (day/month) because the document is in Spanish."


def due(text: str, *, day_first: bool = False) -> str:
    """Return only the deadline read from ``text`` (``""`` when left blank)."""
    return deadline(text, day_first=day_first)[0]


class DatePatternTests(unittest.TestCase):
    """What :data:`DATE` finds in Spanish text."""

    def test_day_de_month_de_year(self) -> None:
        """``29 de noviembre de 2026`` and its ``del`` and abbreviated forms."""
        for text in (
            "29 de noviembre de 2026",
            "29 de noviembre del 2026",
            "29 de nov. de 2026",
            "29 de noviembre",
            "1º de diciembre de 2026",
            "7 dic 2026",
            "7 diciembre 2026",
        ):
            with self.subTest(text=text):
                found = DATE.search(f"entrega el {text} a las 23:59")
                self.assertIsNotNone(found)
                assert found is not None  # narrows the type for mypy
                self.assertEqual(found[0], text)

    def test_month_names_ignore_case_and_accents_are_not_needed(self) -> None:
        """Months have no accents to lose; case never matters."""
        for month in ("ENERO", "Febrero", "marzo", "abril", "MAYO", "junio", "julio"):
            with self.subTest(month=month):
                self.assertIsNotNone(DATE.search(f"3 de {month} de 2027"))
        for month in ("agosto", "septiembre", "setiembre", "octubre", "noviembre"):
            with self.subTest(month=month):
                self.assertIsNotNone(DATE.search(f"3 de {month} de 2026"))

    def test_a_bare_day_and_month_needs_de(self) -> None:
        """``Lab 3 abr 12`` is not a date; ``3 de abril`` is."""
        self.assertIsNone(DATE.search("Lab 3 abr 12"))
        self.assertIsNone(DATE.search("hace 3 dic 12"))
        self.assertIsNone(DATE.search("hace 2 semanas ago 12"))
        self.assertIsNotNone(DATE.search("Lab 3 de abril"))

    def test_numeric_dates_with_a_year(self) -> None:
        """``07/12/2026`` is matched (its order is decided elsewhere)."""
        found = DATE.search("fecha: 07/12/2026 a las 18:30")
        assert found is not None
        self.assertEqual(found[0], "07/12/2026")

    def test_a_weekday_is_not_part_of_the_date(self) -> None:
        """``lunes 7 de diciembre de 2026`` matches from the day number."""
        found = DATE.search("lunes 7 de diciembre de 2026")
        assert found is not None
        self.assertEqual(found[0], "7 de diciembre de 2026")


class ClockPatternTests(unittest.TestCase):
    """Times that follow or precede a date."""

    def test_cues_before_a_time_after_the_date(self) -> None:
        """``a las``, ``antes de las``, ``hasta las`` and a bare comma."""
        for rest in (
            " a las 23:59",
            ", a las 23:59 h",
            " antes de las 23:59",
            " hasta las 23:59",
            " a más tardar a las 23:59",
            ", 23:59",
        ):
            with self.subTest(rest=rest):
                self.assertIsNotNone(CLOCK.match(rest))

    def test_word_times(self) -> None:
        """``medianoche`` and ``mediodía`` (with or without the accent)."""
        for rest in (
            " a la medianoche",
            " al mediodía",
            " al mediodia",
            " antes del mediodía",
            " a las 9 de la mañana",
        ):
            with self.subTest(rest=rest):
                self.assertIsNotNone(CLOCK.match(rest))

    def test_relative_phrases(self) -> None:
        """``el próximo viernes``, ``mañana``, ``hoy`` and ``semana 3`` cue a date."""
        for text in (
            "el próximo viernes",
            "próximo viernes",
            "viernes",
            "este lunes",
            "el miércoles",
            "el sabado",
            "mañana",
            "hoy",
            "semana 3",
            "la semana 3",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(RELATIVE.match(text))


class DeadlineTests(unittest.TestCase):
    """:func:`deadline` reads a Spanish date and time into a local deadline."""

    def test_full_dates_with_times(self) -> None:
        """The headline patterns of a Spanish syllabus."""
        cases = {
            "29 de noviembre de 2026 a las 23:59": "2026-11-29T23:59",
            "lunes 7 de diciembre de 2026 a las 17:00": "2026-12-07T17:00",
            "el lunes 7 de diciembre de 2026, 17:00 h": "2026-12-07T17:00",
            "7 de diciembre del 2026 a las 5:00 p. m.": "2026-12-07T17:00",
            "7 de dic. de 2026 a las 23:59 hrs": "2026-12-07T23:59",
            "7 dic 2026, 14:30": "2026-12-07T14:30",
            "7 DE DICIEMBRE DE 2026 A LAS 11:59 P. M.": "2026-12-07T23:59",
            "miercoles 2 de diciembre de 2026 a las 23:59": "2026-12-02T23:59",
            "MIÉRCOLES 2 DE DICIEMBRE DE 2026 A LAS 23:59": "2026-12-02T23:59",
            "sábado 5 de diciembre de 2026 a las 23:59": "2026-12-05T23:59",
            "3 de setiembre de 2026 a las 23:59": "2026-09-03T23:59",
            "1º de diciembre de 2026 a las 23:59": "2026-12-01T23:59",
            "7 de diciembre de 2026 a las 11:59 pm": "2026-12-07T23:59",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(deadline(text), (expected, NOTE_VERIFY))

    def test_a_time_before_the_date(self) -> None:
        """``a las 11:59 p. m. del 7 de diciembre de 2026`` and similar."""
        cases = {
            "a las 11:59 p. m. del 7 de diciembre de 2026": "2026-12-07T23:59",
            "a las 23:59 del lunes 7 de diciembre de 2026": "2026-12-07T23:59",
            "hasta las 23:59 del 7 de diciembre de 2026": "2026-12-07T23:59",
            "antes de las 9:00 p. m. del 7 de diciembre de 2026": "2026-12-07T21:00",
            "23:59 h del 7 de diciembre de 2026": "2026-12-07T23:59",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(due(text), expected)

    def test_a_day_period_gives_am_or_pm(self) -> None:
        """``de la mañana``, ``de la tarde`` and ``de la noche`` set AM/PM."""
        cases = {
            "7 de diciembre de 2026 antes de las 9 de la mañana": "2026-12-07T09:00",
            "7 de diciembre de 2026 a las 3 de la tarde": "2026-12-07T15:00",
            "7 de diciembre de 2026 a las 9 de la noche": "2026-12-07T21:00",
            "7 de diciembre de 2026 a las 1 de la madrugada": "2026-12-07T01:00",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(due(text), expected)

    def test_an_hour_with_no_am_or_pm_is_left_for_review(self) -> None:
        """``antes de las 9`` could be morning or evening."""
        self.assertEqual(
            deadline("7 de diciembre de 2026 antes de las 9"), ("", NOTE_MERIDIEM)
        )
        self.assertEqual(
            deadline("antes de las 9 del 7 de diciembre de 2026"), ("", NOTE_MERIDIEM)
        )
        self.assertEqual(
            deadline("7 de diciembre de 2026 a las 5:00"), ("", NOTE_MERIDIEM)
        )

    def test_an_hour_after_las_that_is_clearly_24_hour(self) -> None:
        """``a las 17`` and ``a las 09`` need no minutes."""
        self.assertEqual(due("7 de diciembre de 2026 a las 17"), "2026-12-07T17:00")
        self.assertEqual(due("7 de diciembre de 2026 a las 09"), "2026-12-07T09:00")

    def test_midnight_is_left_for_review_and_noon_is_read(self) -> None:
        """``medianoche`` is ambiguous like English midnight; ``mediodía`` is 12:00."""
        for tail in (
            "7 de diciembre de 2026 a la medianoche",
            "7 de diciembre de 2026 a las 12 de la noche",
            "a la medianoche del 7 de diciembre de 2026",
        ):
            with self.subTest(tail=tail):
                self.assertEqual(deadline(tail), ("", NOTE_MIDNIGHT))
        for tail in (
            "7 de diciembre de 2026 al mediodía",
            "7 de diciembre de 2026 al mediodia",
            "al mediodía del 7 de diciembre de 2026",
        ):
            with self.subTest(tail=tail):
                self.assertEqual(due(tail), "2026-12-07T12:00")

    def test_no_year_or_no_time_is_left_blank(self) -> None:
        """Like English, a date without a year or a time is never guessed."""
        self.assertEqual(deadline("29 de noviembre a las 23:59"), ("", NOTE_MISSING))
        self.assertEqual(deadline("29 de noviembre de 2026"), ("", NOTE_MISSING))

    def test_two_dates_are_left_for_review(self) -> None:
        """Two Spanish dates in one phrase are ambiguous."""
        self.assertEqual(
            due("7 de diciembre de 2026 o 8 de diciembre de 2026 a las 23:59"), ""
        )

    def test_an_impossible_date_is_left_blank(self) -> None:
        """``31 de febrero de 2026`` does not exist."""
        self.assertEqual(
            deadline("31 de febrero de 2026 a las 23:59"), ("", NOTE_MISSING)
        )


class DayFirstTests(unittest.TestCase):
    """Numeric dates: day-first only when the caller says the text is Spanish."""

    def test_english_reading_is_unchanged(self) -> None:
        """Without the switch, ``07/12/2026`` is ambiguous and stays blank."""
        self.assertEqual(deadline("07/12/2026 a las 18:30"), ("", NOTE_AMBIGUOUS))
        self.assertEqual(deadline("07/12/2026 at 6:30 PM"), ("", NOTE_AMBIGUOUS))

    def test_english_month_first_with_a_big_day_is_unchanged(self) -> None:
        """``12/16/2026`` is December 16 as before, without the switch."""
        self.assertEqual(due("12/16/2026 at 5 PM"), "2026-12-16T17:00")

    def test_day_first_reads_the_day_before_the_month_and_says_so(self) -> None:
        """``07/12/2026`` is 7 December, with the reviewer note."""
        self.assertEqual(
            deadline("07/12/2026 a las 18:30", day_first=True),
            ("2026-12-07T18:30", f"{DAY_FIRST_NOTE} {NOTE_VERIFY}"),
        )
        self.assertEqual(due("el 3/4/2026, 18:30", day_first=True), "2026-04-03T18:30")

    def test_day_first_needs_no_note_when_only_one_order_is_possible(self) -> None:
        """``16/12/2026`` can only be 16 December."""
        self.assertEqual(
            deadline("16/12/2026 a las 18:30", day_first=True),
            ("2026-12-16T18:30", NOTE_VERIFY),
        )

    def test_a_month_first_date_in_a_day_first_document_is_left_for_review(
        self,
    ) -> None:
        """``12/16/2026`` has no month 16: do not guess which order was meant."""
        self.assertEqual(
            deadline("12/16/2026 a las 18:30", day_first=True), ("", NOTE_AMBIGUOUS)
        )

    def test_names_and_iso_dates_ignore_the_switch(self) -> None:
        """Only slash dates depend on the order."""
        self.assertEqual(due("2026-12-07 18:30", day_first=True), "2026-12-07T18:30")
        self.assertEqual(
            due("7 de diciembre de 2026 a las 18:30", day_first=True),
            "2026-12-07T18:30",
        )
        self.assertEqual(
            due("Dec 7, 2026 at 6:30 PM", day_first=True), "2026-12-07T18:30"
        )

    def test_a_time_missing_still_wins_over_the_order_note(self) -> None:
        """A date with no usable time stays blank with the time's note."""
        self.assertEqual(deadline("07/12/2026", day_first=True), ("", NOTE_MISSING))

    def test_a_named_zone_converts_after_a_day_first_reading(self) -> None:
        """The order note is kept beside the conversion note."""
        result, note = deadline(
            "07/12/2026 a las 22:00 ET",
            ZoneInfo("America/Chicago"),
            day_first=True,
        )
        self.assertEqual(result, "2026-12-07T21:00")
        self.assertTrue(note.startswith(DAY_FIRST_NOTE))
        self.assertIn("Converted from ET", note)


class ZoneTests(unittest.TestCase):
    """Spanish zone names mark a zoned time and are never converted."""

    NAMES = (
        "hora del este",
        "hora del centro",
        "hora de la montaña",
        "hora del Pacífico",
        "hora central",
        "hora estándar del este",
        "horario estándar del Pacífico",
        "tiempo del este",
        "hora de la costa este",
        "hora de Madrid",
        "hora de la Ciudad de México",
        "hora peninsular",
    )

    def test_a_spanish_zone_is_left_for_review_without_a_workspace(self) -> None:
        """``(hora del este)`` is a zone, so the time is not local."""
        for name in self.NAMES:
            with self.subTest(name=name):
                self.assertEqual(
                    deadline(f"21 de diciembre de 2026 a las 22:00 ({name})"),
                    ("", NOTE_ZONED),
                )
                self.assertEqual(
                    deadline(f"21 de diciembre de 2026 a las 22:00 {name}"),
                    ("", NOTE_ZONED),
                )

    def test_a_spanish_zone_is_not_converted_even_with_a_workspace(self) -> None:
        """``hora del centro`` is US Central in Texas and Mexico's no-DST zone."""
        for name in self.NAMES:
            with self.subTest(name=name):
                self.assertEqual(
                    deadline(
                        f"21 de diciembre de 2026 a las 22:00 ({name})",
                        ZoneInfo("America/Mexico_City"),
                    ),
                    ("", NOTE_ZONED),
                )

    def test_hora_de_entrega_is_not_a_zone(self) -> None:
        """``hora de entrega`` and ``hora local`` name no zone."""
        self.assertEqual(
            due("21 de diciembre de 2026 a las 22:00 (hora de entrega)"),
            "2026-12-21T22:00",
        )
        self.assertEqual(
            due("21 de diciembre de 2026 a las 22:00 hora local"), "2026-12-21T22:00"
        )

    def test_an_hour_after_las_is_never_a_morning_guess(self) -> None:
        """``a las 5`` is blank even after an ISO date; ``a las 17`` is read."""
        self.assertEqual(
            deadline("2026-12-07 a las 5", day_first=True), ("", NOTE_MERIDIEM)
        )
        self.assertEqual(due("2026-12-07 a las 17", day_first=True), "2026-12-07T17:00")

    def test_a_night_hour_near_midnight_is_left_for_review(self) -> None:
        """``de la noche`` is PM from 6; around midnight the date is unclear."""
        for text, expected in (
            ("7 de diciembre de 2026 a las 9 de la noche", "2026-12-07T21:00"),
            ("7 de diciembre de 2026 a las 6 de la noche", "2026-12-07T18:00"),
        ):
            with self.subTest(text=text):
                self.assertEqual(due(text), expected)
        for text in (
            "7 de diciembre de 2026 a las 5 de la noche",
            "7 de diciembre de 2026 a las 2 de la noche",
        ):
            with self.subTest(text=text):
                self.assertEqual(deadline(text), ("", NOTE_MERIDIEM))
        for text in (
            "7 de diciembre de 2026 a las 12 de la noche",
            "7 de diciembre de 2026 a las 12:30 de la noche",
        ):
            with self.subTest(text=text):
                self.assertEqual(deadline(text), ("", NOTE_MIDNIGHT))


class LinearTimeTests(unittest.TestCase):
    """Hostile inputs do not make the new patterns slow."""

    LIMIT = 1.0

    def timed(self, text: str) -> float:
        """Run every pattern and :func:`deadline` over ``text``; return seconds."""
        started = time.perf_counter()
        list(DATE.finditer(text))
        CLOCK.match(text)
        RELATIVE.match(text)
        deadline(text)
        deadline(text, day_first=True)
        return time.perf_counter() - started

    def test_repeated_fragments(self) -> None:
        """Long runs of the words and digits the patterns are built from."""
        size = 20_000
        hostile = {
            "de": "7 de " * size,
            "spaces": "7" + " " * 100_000 + "de",
            "months": "7 de diciembre " * size,
            "years": "7 de diciembre de " * size,
            "cues": "a las " * size,
            "antes": "antes de las " * size,
            "digits": "1" * 100_000,
            "slash": "1/" * 50_000,
            "colon": "9:" * 50_000,
            "periods": "de la " * size + "mañana",
            "weekdays": "el próximo " * size,
            "zone": "(hora del " * size,
        }
        for name, text in hostile.items():
            with self.subTest(name=name):
                self.assertLess(self.timed(text), self.LIMIT)
