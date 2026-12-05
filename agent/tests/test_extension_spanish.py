"""The extension email in Spanish: facts, template, prompt and the fact check.

The student picks the email's language in the dialog (it defaults to the UI
language). The server builds every fact, the greeting, the closing and the
template fallback in that language, and the validator checks names, dates and
hours as Spanish writes them. English output is covered by
``test_extension.py`` and must not change.
"""

import json
import unittest
from dataclasses import replace
from datetime import UTC, datetime

from agent.extension import (
    Facts,
    build_prompt,
    check_paragraph,
    subject_and_body,
    template_paragraph,
    when_text,
)
from agent.tests.test_extension import (
    CSRF,
    GOOD,
    ZONE,
    ExtensionHarness,
    reply,
)

DUE = "miércoles 25 de noviembre de 2026, 10:30 EST"
NEW_DUE = "jueves 26 de noviembre de 2026, 10:30 EST"
GOOD_ES = (
    f"Le escribo por Quiz de CHEM 101, que vence el {DUE}. "
    "Tengo un conflicto de horario: mi plan no tiene espacio para las "
    "1 h 30 min de trabajo que aún necesito. "
    f"¿Sería posible extender la fecha de entrega al {NEW_DUE}? "
    "Si no, puedo entregar a tiempo la parte que ya terminé."
)
ES = {"X-Chat-Language": "es", **CSRF}
BASE = Facts(
    title="Quiz",
    course="CHEM 101",
    timezone=ZONE,
    due=datetime(2026, 11, 25, 15, 30, tzinfo=UTC),
    remaining_minutes=90,
    planned_minutes=0,
    new_due=datetime(2026, 11, 26, 15, 30, tzinfo=UTC),
    lang="es",
)


def spanish(
    *,
    new_due: datetime | None = BASE.new_due,
    planned_minutes: int = 0,
    capacity: tuple[int, int] | None = None,
) -> Facts:
    """The Quiz fact sheet in Spanish, optionally changed."""
    return replace(
        BASE, new_due=new_due, planned_minutes=planned_minutes, capacity=capacity
    )


class SpanishFormattingTests(unittest.TestCase):
    """Facts, subject, frame and template read in Spanish."""

    def test_dates_read_the_way_spanish_writes_them(self) -> None:
        """Weekday, day de month de year, a 24-hour time and the zone."""
        self.assertEqual(when_text(BASE.due, ZONE, "es"), DUE)
        self.assertEqual(
            when_text(datetime(2026, 12, 4, 22, 0, tzinfo=UTC), ZONE, "es"),
            "viernes 4 de diciembre de 2026, 17:00 EST",
        )

    def test_subject_greeting_and_closing(self) -> None:
        """The server's frame, with Spanish placeholders."""
        subject, body = subject_and_body(BASE, "Párrafo.")
        self.assertEqual(subject, "Solicitud de prórroga: Quiz (CHEM 101)")
        self.assertEqual(
            body,
            "Estimado/a [Nombre del profesor]:\n\nPárrafo.\n\nGracias,\n[Tu nombre]",
        )

    def test_the_template_is_spanish_and_passes_its_own_check(self) -> None:
        """The fallback obeys the same rules as the model, in Spanish."""
        paragraph = template_paragraph(BASE)
        self.assertIn(DUE, paragraph)
        self.assertIn(NEW_DUE, paragraph)
        self.assertIn("1 h 30 min", paragraph)
        self.assertNotIn("Would", paragraph)
        self.assertEqual(check_paragraph(paragraph, BASE), paragraph)

    def test_the_template_without_a_date_or_with_capacity(self) -> None:
        """No date is invented; the capacity cause quotes real numbers."""
        no_date = template_paragraph(spanish(new_due=None, planned_minutes=30))
        self.assertIn("un poco más de tiempo", no_date)
        self.assertIn("30 min de los 1 h 30 min", no_date)
        with_capacity = spanish(capacity=(180, 90))
        capacity = template_paragraph(with_capacity)
        self.assertIn("suma 3 h y solo hay 1 h 30 min", capacity)
        self.assertEqual(check_paragraph(capacity, with_capacity), capacity)

    def test_the_prompt_asks_for_spanish_and_carries_spanish_facts(self) -> None:
        """The model is told the language and given dates it can copy."""
        user = build_prompt(BASE)[1]["content"]
        self.assertIn("Write the paragraph in Spanish", user)
        self.assertIn(DUE, user)
        self.assertIn(NEW_DUE, user)
        english = build_prompt(replace(BASE, lang="en"))[1]["content"]
        self.assertNotIn("Spanish", english)


class SpanishCheckTests(unittest.TestCase):
    """The validator reads Spanish names, dates, hours and spans."""

    def test_a_complete_reply_is_accepted(self) -> None:
        """Server-formatted dates and the facts' duration pass."""
        self.assertEqual(check_paragraph(GOOD_ES, BASE), GOOD_ES)

    def test_ordinary_spanish_forms_of_the_same_instants_pass(self) -> None:
        """Other spellings of the same day and time are the same fact."""
        variants = (
            (DUE, "el miércoles 25 de noviembre a las 10:30"),
            (DUE, "el 25 de noviembre de 2026 a las 10:30 h"),
            (DUE, "el 25 de noviembre a las 10:30 a. m."),
            (NEW_DUE, "el jueves 26 de nov a las 10:30"),
            (NEW_DUE, "el 26 de noviembre, 10:30 horas"),
            ("1 h 30 min", "1,5 horas"),
            ("1 h 30 min", "noventa minutos"),
            ("1 h 30 min", "90 minutos"),
            ("1 h 30 min", "una hora y 30 minutos"),
        )
        for original, replacement in variants:
            with self.subTest(replacement=replacement):
                text = GOOD_ES.replace(original, replacement)
                self.assertEqual(check_paragraph(text, BASE), text)

    def test_unaccented_names_and_the_day_alone_pass(self) -> None:
        """A missing accent or a bare weekday is not a contradiction."""
        text = GOOD_ES.replace("miércoles", "miercoles")
        self.assertIsNotNone(check_paragraph(text, BASE))
        text = GOOD_ES.replace("ya terminé", "ya terminé para el miércoles")
        self.assertIsNotNone(check_paragraph(text, BASE))

    def test_wrong_facts_are_rejected(self) -> None:
        """A different date, hour, weekday, title or duration falls back."""
        wrong = (
            GOOD_ES.replace("26 de noviembre", "27 de noviembre"),
            GOOD_ES.replace("2026, 10:30 EST?", "2026, 11:30 EST?"),
            GOOD_ES.replace("jueves 26", "viernes 26"),
            GOOD_ES.replace("Quiz", "Examen"),
            GOOD_ES.replace("1 h 30 min", "5 horas"),
            GOOD_ES.replace("1 h 30 min", "cinco horas"),
            GOOD_ES.replace("ya terminé", "ya terminé y entrego el 30 de noviembre"),
            GOOD_ES.replace("ya terminé", "ya terminé antes de las 5:00 p. m."),
            GOOD_ES.replace("ya terminé", "ya terminé en unos días"),
            GOOD_ES.replace("ya terminé", "ya terminé en tres días"),
            GOOD_ES.replace("ya terminé", "ya terminé en 2029"),
            GOOD_ES.replace(f"al {NEW_DUE}", "a otra fecha"),
        )
        for text in wrong:
            with self.subTest(text=text[-60:]):
                self.assertIsNone(check_paragraph(text, BASE))

    def test_units_must_agree_with_the_facts(self) -> None:
        """The right number with the wrong unit is still a wrong duration."""
        for wrong in ("noventa horas", "90 h", "1,5 minutos", "dos horas"):
            with self.subTest(wrong=wrong):
                text = GOOD_ES.replace("1 h 30 min", wrong)
                self.assertIsNone(check_paragraph(text, BASE))
        for fine in ("noventa minutos", "una hora y media", "1 h", "30 min"):
            with self.subTest(fine=fine):
                text = GOOD_ES.replace("1 h 30 min", fine)
                self.assertIsNotNone(check_paragraph(text, BASE))

    def test_a_span_must_match_the_real_gap(self) -> None:
        """A week is not a day, and months are never the extension."""
        for wrong in (
            "pido una semana más",
            "pido dos semanas",
            "pido un mes",
            "pido 7 días",
        ):
            with self.subTest(wrong=wrong):
                text = GOOD_ES.replace("ya terminé", f"ya terminé y {wrong}")
                self.assertIsNone(check_paragraph(text, BASE))
        text = GOOD_ES.replace("ya terminé", "ya terminé y pido 1 día más")
        self.assertIsNotNone(check_paragraph(text, BASE))
        week = replace(BASE, new_due=datetime(2026, 12, 2, 15, 30, tzinfo=UTC))
        week_text = GOOD_ES.replace(
            NEW_DUE, "miércoles 2 de diciembre de 2026, 10:30 EST"
        )
        week_text = week_text.replace("ya terminé", "ya terminé y pido una semana más")
        self.assertIsNotNone(check_paragraph(week_text, week))

    def test_a_contradicting_meridiem_is_rejected(self) -> None:
        """10:30 p. m. is not 10:30, but 10:30 and 10:30 a. m. are."""
        late = GOOD_ES.replace(NEW_DUE, "jueves 26 de noviembre de 2026, 10:30 p. m.")
        self.assertIsNone(check_paragraph(late, BASE))
        due_late = GOOD_ES.replace(
            DUE, "miércoles 25 de noviembre de 2026, 10:30 p. m."
        )
        self.assertIsNone(check_paragraph(due_late, BASE))
        for fine in ("10:30", "10:30 a. m.", "10:30 h"):
            text = GOOD_ES.replace(
                "26 de noviembre de 2026, 10:30 EST", f"26 de noviembre de 2026, {fine}"
            )
            with self.subTest(fine=fine):
                self.assertIsNotNone(check_paragraph(text, BASE))

    def test_the_extension_length_may_be_named(self) -> None:
        """One day is the length of this extension."""
        text = GOOD_ES.replace("ya terminé", "ya terminé y pido solo un día más")
        self.assertIsNotNone(check_paragraph(text, BASE))

    def test_english_text_does_not_pass_as_spanish(self) -> None:
        """An English paragraph is not accepted for a Spanish email."""
        self.assertIsNone(check_paragraph(GOOD, BASE))

    def test_a_spanish_greeting_and_sign_off_are_dropped(self) -> None:
        """The server adds its own frame, so the model's is trimmed."""
        wrapped = f"Estimado profesor:\n\n{GOOD_ES}\n\nSaludos cordiales,\n[Tu nombre]"
        self.assertEqual(check_paragraph(wrapped, BASE), GOOD_ES)

    def test_markup_still_falls_back(self) -> None:
        """Brackets mid-sentence are not a frame."""
        self.assertIsNone(check_paragraph(GOOD_ES.replace("conflicto", "[x]"), BASE))


class SpanishEndpointTests(ExtensionHarness):
    """The endpoint's language choice and defaults."""

    def test_the_chosen_language_writes_the_whole_email(self) -> None:
        """An explicit ``language`` gives a Spanish subject, frame and body."""
        self.handler = reply(GOOD_ES)
        response = self.draft(language="es")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["source"], "assistant", data)
        self.assertEqual(data["subject"], "Solicitud de prórroga: Quiz (CHEM 101)")
        self.assertTrue(data["body"].startswith("Estimado/a [Nombre del profesor]:"))
        self.assertTrue(data["body"].endswith("Gracias,\n[Tu nombre]"))
        self.assertIn(GOOD_ES, data["body"])
        self.assertEqual(data["new_deadline"], NEW_DUE)
        self.assertEqual(data["language"], "es")
        sent = json.loads(self.requests[0].content.decode())
        self.assertIn("Write the paragraph in Spanish", json.dumps(sent))

    def test_it_defaults_to_the_ui_language(self) -> None:
        """No ``language``: the request's language decides; English otherwise."""
        spanish_default = self.draft(headers=ES).json()
        self.assertEqual(spanish_default["language"], "es")
        self.assertEqual(spanish_default["source"], "template")
        self.assertTrue(spanish_default["subject"].startswith("Solicitud de"))
        english = self.draft().json()
        self.assertEqual(english["language"], "en")
        self.assertEqual(
            english["subject"], "Request for an extension: Quiz (CHEM 101)"
        )

    def test_an_explicit_choice_beats_the_ui_language(self) -> None:
        """A Spanish UI can ask for an English email."""
        english = self.draft(headers=ES, language="en").json()
        self.assertEqual(
            english["subject"], "Request for an extension: Quiz (CHEM 101)"
        )
        self.assertTrue(english["body"].startswith("Dear [Instructor name],"))
        self.assertEqual(english["new_deadline"], "Thu, Nov 26, 2026 at 10:30 AM EST")

    def test_a_wrong_language_reply_falls_back_to_the_spanish_template(self) -> None:
        """An English paragraph for a Spanish email is rejected."""
        self.handler = reply(GOOD)
        data = self.draft(language="es").json()
        self.assertEqual(data["source"], "template")
        self.assertEqual(data["reason"], "rejected")
        self.assertIn(NEW_DUE, data["body"])

    def test_only_offered_languages_are_accepted(self) -> None:
        """Anything but en or es is a validation error."""
        self.assertEqual(self.draft(language="fr").status_code, 422)


if __name__ == "__main__":
    unittest.main()
