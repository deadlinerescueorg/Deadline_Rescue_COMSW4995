"""Spanish syllabi through the rules reader and the advisers.

Covers the rules reader, the kind and weight advisers and the year suggestion.
Each test states a Spanish line and what the reviewer should see. The
English-document tests at the end pin that nothing about English changed.
"""

import unittest
from datetime import date

from intake.assisted import ground
from intake.documents import Candidate, extract
from intake.kinds import suggest_kind
from intake.language import reads_day_first
from intake.suggest import add_suggestions, suggest, term_of
from intake.weights import extract_weights, match_category, tokens

DAY_FIRST_NOTE = "Read as 7 Dec (day/month) because the document is in Spanish."
COURSE = "Curso: Estadística Aplicada\n"


def drafts(text: str, header: str = COURSE) -> list[Candidate]:
    """Extract the drafts of a Spanish document made of ``header`` and ``text``."""
    return extract([header + text], "Paste")


def one(text: str, header: str = COURSE) -> Candidate:
    """Extract exactly one draft."""
    rows = drafts(text, header)
    if len(rows) != 1:
        raise AssertionError(f"expected one draft, got {[r['title'] for r in rows]!r}")
    return rows[0]


class DuePhraseTests(unittest.TestCase):
    """Spanish due cues name the task and carry its date."""

    def test_each_due_cue_starts_a_draft_titled_before_it(self) -> None:
        """``fecha límite``, ``entrega``, ``se entrega`` and ``vence`` are cues."""
        when = "29 de noviembre de 2026 a las 23:59"
        for cue in (
            "– fecha límite:",
            "– fecha de entrega:",
            "– entrega:",
            "– entrega el",
            "– se entrega el",
            "– vence el",
            "vence",
        ):
            with self.subTest(cue=cue):
                found = one(f"Tarea 1 {cue} {when}")
                self.assertEqual(found["title"], "Tarea 1")
                self.assertEqual(found["due"], "2026-11-29T23:59")
                self.assertEqual(found["course"], "Estadística Aplicada")

    def test_a_cue_before_a_numeric_date_without_a_year(self) -> None:
        """``entrega 7/12`` is a cue, not a name; no year means no deadline."""
        found = one("Tarea 6 – entrega 7/12 a las 23:59")
        self.assertEqual(found["title"], "Tarea 6")
        self.assertEqual(found["due"], "")

    def test_task_nouns_start_a_draft_without_a_cue(self) -> None:
        """Exam, midterm, project, lab, test and quiz words name work."""
        for noun in (
            "Examen final",
            "Parcial 2",
            "Proyecto final",
            "Laboratorio 3",
            "Prueba 3",
            "Quiz 4",
            "Tarea 5",
            "Práctica 2",
            "Taller 1",
        ):
            with self.subTest(noun=noun):
                found = one(f"{noun} el 18 de diciembre de 2026 a las 15:00")
                self.assertEqual(found["title"], noun)
                self.assertEqual(found["due"], "2026-12-18T15:00")

    def test_an_entrega_name_is_not_a_cue(self) -> None:
        """``Entrega 3`` names the work; ``entrega 7/12`` is the cue."""
        found = one("Entrega 3 – 7 de diciembre de 2026 a las 23:59")
        self.assertEqual(found["title"], "Entrega 3")
        self.assertEqual(found["due"], "2026-12-07T23:59")

    def test_a_weekday_before_the_date_is_not_part_of_the_title(self) -> None:
        """``Examen parcial el martes 1 de diciembre`` is titled ``Examen parcial``."""
        found = one("Examen parcial el martes 1 de diciembre de 2026 a las 14:00.")
        self.assertEqual(found["title"], "Examen parcial")
        self.assertEqual(found["due"], "2026-12-01T14:00")

    def test_uppercase_and_unaccented_text(self) -> None:
        """Case and missing accents change nothing."""
        found = one(
            "TAREA 1 – ENTREGA EL MIERCOLES 2 DE DICIEMBRE DE 2026 A LAS 11:59 P. M."
        )
        self.assertEqual(found["title"], "TAREA 1")
        self.assertEqual(found["due"], "2026-12-02T23:59")

    def test_a_relative_due_is_a_blank_reviewable_draft(self) -> None:
        """``el próximo viernes`` and ``semana 3`` name no calendar date."""
        for tail in ("entrega el próximo viernes", "fecha límite: semana 3"):
            with self.subTest(tail=tail):
                found = one(f"Reseña crítica – {tail}")
                self.assertEqual(found["title"], "Reseña crítica")
                self.assertEqual(found["due"], "")
                self.assertTrue(found["needs_date_review"])

    def test_course_headings(self) -> None:
        """``Curso:``, ``Asignatura:`` and ``Materia:`` set the course."""
        for label in ("Curso", "Asignatura", "Materia", "CURSO"):
            with self.subTest(label=label):
                found = one(
                    "Tarea 1 – entrega: 29 de noviembre de 2026 a las 23:59",
                    header=f"{label}: Álgebra Lineal\n",
                )
                self.assertEqual(found["course"], "Álgebra Lineal")

    def test_a_table_with_spanish_headers(self) -> None:
        """``Evaluación | Fecha de entrega`` reads one draft per row."""
        rows = drafts(
            "| Evaluación | Fecha de entrega | Peso |\n"
            "|---|---|---|\n"
            "| Taller 1 | 30 de noviembre de 2026, 23:59 h | 10 % |\n"
            "| Examen final | 16 de diciembre de 2026 | 40 % |\n"
        )
        self.assertEqual(
            [(r["title"], r["due"]) for r in rows],
            [("Taller 1", "2026-11-30T23:59"), ("Examen final", "")],
        )

    def test_noise_is_not_drafted(self) -> None:
        """Office hours, registrar deadlines, review sessions, cancelled classes."""
        rows = drafts(
            "El horario de atención es el martes 3 de noviembre de 2026 a las 15:00.\n"
            "La fecha límite para dar de baja la asignatura es el 20 de noviembre "
            "de 2026.\n"
            "Sesión de repaso del examen final – jueves 10 de diciembre de 2026 "
            "a las 16:00\n"
            "Repaso para el parcial – lunes 9 de noviembre de 2026 a las 16:00\n"
            "Clase cancelada: 5 de noviembre de 2026\n"
            "Tarea 9 cancelada – entrega el 6 de noviembre de 2026 a las 23:59\n"
            "Las tareas no se aceptan fuera de plazo.\n"
            "Los estudiantes deben entregar el informe por la plataforma.\n"
            "Las tareas son individuales.\n"
            "Ensayo – fecha límite: 11 de diciembre de 2026 a las 23:59\n"
        )
        self.assertEqual([r["title"] for r in rows], ["Ensayo"])

    def test_a_spanish_zone_is_left_for_review(self) -> None:
        """A deadline in ``hora del este`` is not read as local time."""
        found = one(
            "Proyecto final – fecha límite: 21 de diciembre de 2026 a las 22:00 "
            "(hora del este)"
        )
        self.assertEqual(found["due"], "")


class DayFirstDocumentTests(unittest.TestCase):
    """Numeric dates follow the document's language."""

    LINE = "Tarea 3 – fecha de entrega: 07/12/2026 a las 18:30"

    def test_a_spanish_document_reads_day_first_and_says_so(self) -> None:
        """``07/12/2026`` is 7 December with the reviewer note."""
        found = one(self.LINE)
        self.assertEqual(found["due"], "2026-12-07T18:30")
        self.assertTrue(found["note"].startswith(DAY_FIRST_NOTE), found["note"])
        self.assertFalse(found["needs_date_review"])

    def test_an_unambiguous_numeric_date_has_no_order_note(self) -> None:
        """``16/12/2026`` can only be December 16."""
        found = one("Tarea 4 – fecha de entrega: 16/12/2026 a las 18:30")
        self.assertEqual(found["due"], "2026-12-16T18:30")
        self.assertNotIn("day/month", found["note"])

    def test_the_same_numbers_in_an_english_document_stay_ambiguous(self) -> None:
        """No switch for English: blank, with the old note."""
        rows = extract(
            [
                "Course: Applied Statistics\n"
                "Homework 3 is due 07/12/2026 at 6:30 PM on the course site.\n"
            ],
            "Paste",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["due"], "")
        self.assertIn("Numeric date order is ambiguous", rows[0]["note"])

    def test_an_english_document_with_spanish_words_stays_month_first(self) -> None:
        """A Spanish assignment name does not make the document Spanish."""
        rows = extract(
            [
                "Course: Spanish 201 – Intermediate Spanish\n"
                "Tarea 1 (written homework) is due 07/12/2026 at 5 PM.\n"
                "Final composition – due Dec 14, 2026 at 11:59 PM.\n"
            ],
            "Paste",
        )
        self.assertEqual(
            [(r["title"], r["due"]) for r in rows],
            [
                ("Tarea 1 (written homework)", ""),
                ("Final composition", "2026-12-14T23:59"),
            ],
        )

    def test_the_grounded_reader_uses_the_document_language(self) -> None:
        """A model's quote is parsed day-first only in a Spanish document."""
        spanish = f"{COURSE}{self.LINE}\n"
        item = {
            "title": "Tarea 3",
            "course": "Estadística Aplicada",
            "source_quote": self.LINE,
            "due_text": "07/12/2026 a las 18:30",
        }
        found, _ = ground([item], [spanish], "Paste", None)
        self.assertEqual(found[0]["due"], "2026-12-07T18:30")
        english = (
            "Course: Applied Statistics\n"
            "Homework 3 is due 07/12/2026 at 6:30 PM on the course site.\n"
        )
        item = {
            "title": "Homework 3",
            "course": "Applied Statistics",
            "source_quote": "Homework 3 is due 07/12/2026 at 6:30 PM",
            "due_text": "07/12/2026 at 6:30 PM",
        }
        found, _ = ground([item], [english], "Paste", None)
        self.assertEqual(found[0]["due"], "")


class KindTests(unittest.TestCase):
    """Spanish exam and quiz titles are suggested as exams."""

    def test_exam_titles(self) -> None:
        """``Examen``, ``Parcial``, ``Quiz`` and a numbered ``Prueba``."""
        for title, word in (
            ("Examen final", "Examen"),
            ("Primer examen parcial", "examen"),
            ("Exámenes parciales", "Exámenes"),
            ("Parcial 2", "Parcial"),
            ("Quiz 3", "Quiz"),
            ("Prueba 3", "Prueba 3"),
            ("EXAMEN FINAL", "EXAMEN"),
        ):
            with self.subTest(title=title):
                self.assertEqual(suggest_kind(title), {"kind": "exam", "word": word})

    def test_other_titles(self) -> None:
        """Tareas, proyectos and an unnumbered ``prueba de concepto`` are not."""
        for title in (
            "Tarea 4",
            "Proyecto final",
            "Laboratorio 2",
            "Prueba de concepto",
        ):
            with self.subTest(title=title):
                self.assertIsNone(suggest_kind(title))


class WeightTests(unittest.TestCase):
    """Spanish grade weights."""

    def read(self, text: str) -> dict[str, float]:
        """Return ``{category: percent}`` read from ``text``."""
        return {w["category"]: w["percent"] for w in extract_weights([text])}

    def test_spaced_percent_and_por_ciento(self) -> None:
        """``30 %``, ``30%`` and ``30 por ciento``."""
        text = "Tareas: 30 %\nProyecto final: 30%\nParticipación: 10 por ciento\n"
        self.assertEqual(
            self.read(text),
            {"Tareas": 30, "Proyecto final": 30, "Participación": 10},
        )

    def test_vale_and_other_worth_verbs(self) -> None:
        """``vale 20 %`` and its relatives."""
        text = (
            "El examen final vale 20 %.\n"
            "Los quizzes valen 10 %.\n"
            "La participación equivale al 5 %.\n"
        )
        weights = self.read(text)
        self.assertEqual(weights.get("examen final"), 20)
        self.assertEqual(weights.get("quizzes"), 10)

    def test_of_the_final_grade(self) -> None:
        """``vale 20 % de la nota final`` and ``de la calificación``."""
        text = (
            "Los exámenes parciales valen 40 % de la nota final y el proyecto vale "
            "30 % de la calificación final.\n"
        )
        self.assertEqual(self.read(text), {"exámenes parciales": 40, "proyecto": 30})

    def test_a_table_with_a_peso_column(self) -> None:
        """``Evaluación | Peso`` is a weight table."""
        text = (
            "| Evaluación | Peso |\n|---|---|\n| Tareas | 30 % |\n"
            "| Examen final | 40 % |\n"
        )
        self.assertEqual(self.read(text), {"Tareas": 30, "Examen final": 40})

    def test_a_percent_first_list_in_a_grading_section(self) -> None:
        """``Evaluación`` opens a grading section."""
        text = "Evaluación\n30 % Tareas\n20 % Examen parcial\n"
        self.assertEqual(self.read(text), {"Tareas": 30, "Examen parcial": 20})

    def test_percents_that_are_not_weights(self) -> None:
        """Penalties and attendance requirements are skipped."""
        text = (
            "Penalización: 10 % por día de retraso.\n"
            "Se requiere 100 % de asistencia al laboratorio.\n"
        )
        self.assertEqual(self.read(text), {})

    def test_spanish_titles_match_their_category(self) -> None:
        """Plural, case and accents do not stop ``Exámenes`` matching ``Examen``."""
        weights = extract_weights(["Exámenes parciales: 40 %\nTareas: 30 %\n"])
        match = match_category("Examen parcial 1", weights)
        self.assertEqual(match["category"] if match else None, "Exámenes parciales")
        match = match_category("Tarea 3", weights)
        self.assertEqual(match["category"] if match else None, "Tareas")
        self.assertIsNone(match_category("Proyecto final", weights))

    def test_tokens_fold_accents_and_spanish_plurals(self) -> None:
        """Plurals of common course nouns reduce to one form."""
        self.assertEqual(tokens("Exámenes"), ["examen"])
        self.assertEqual(tokens("Presentaciones"), ["presentacion"])
        self.assertEqual(tokens("Parciales"), ["parcial"])
        self.assertEqual(tokens("Laboratorios de Física"), ["laboratorio", "fisica"])


class SuggestTests(unittest.TestCase):
    """The year suggestion reads Spanish terms, months and numeric order."""

    def pick(self, excerpt: str, text: str, today: date | None = None) -> str:
        """Return the suggestion for ``excerpt`` in the document ``text``."""
        found = suggest(excerpt, text, today, None)
        return found[0] if found else ""

    def test_term_names(self) -> None:
        """``Otoño 2026``, ``Primavera 2027``, ``semestre de otoño``."""
        cases = {
            "Otoño 2026": ("fall", 2026),
            "otono 2026": ("fall", 2026),
            "OTOÑO DE 2026": ("fall", 2026),
            "Semestre de otoño 2026": ("fall", 2026),
            "semestre de otoño de 2026": ("fall", 2026),
            "Primavera 2027": ("spring", 2027),
            "Semestre de primavera 2027": ("spring", 2027),
            "Verano 2027": ("summer", 2027),
            "2026 Otoño": ("fall", 2026),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(term_of(f"{text}\nTarea 1"), expected)

    def test_two_different_terms_give_none(self) -> None:
        """Like English: ambiguous terms are not chosen."""
        self.assertIsNone(term_of("Otoño 2026 y Primavera 2027"))

    def test_a_spanish_month_name_without_a_year(self) -> None:
        """``29 de noviembre`` in an autumn 2026 document is 29 Nov 2026."""
        text = (
            "Curso: Cálculo II\nSemestre de otoño 2026\n"
            "Tarea 5 – entrega el 29 de noviembre\n"
        )
        found = suggest("Tarea 5 – entrega el 29 de noviembre", text, None, None)
        assert found is not None
        self.assertEqual(found[0], "2026-11-29")
        self.assertIn("Fall 2026", found[1])

    def test_a_time_comes_along(self) -> None:
        """``a las 23:59`` makes the suggestion a datetime."""
        text = (
            "Semestre de otoño 2026\nTarea 5 – entrega el 29 de noviembre a las 23:59\n"
        )
        self.assertEqual(
            self.pick("Tarea 5 – entrega el 29 de noviembre a las 23:59", text),
            "2026-11-29T23:59",
        )

    def test_january_after_a_fall_term_is_next_year(self) -> None:
        """``15 de enero`` in the fall 2026 term is in 2027."""
        text = "Otoño 2026\nTarea 9 – entrega el 15 de enero\n"
        self.assertEqual(
            self.pick("Tarea 9 – entrega el 15 de enero", text), "2027-01-15"
        )

    def test_spring_term(self) -> None:
        """``15 de febrero`` in ``Primavera 2027``."""
        text = "Primavera 2027\nTarea 2 – entrega el 15 de febrero\n"
        self.assertEqual(
            self.pick("Tarea 2 – entrega el 15 de febrero", text), "2027-02-15"
        )

    def test_numeric_dates_are_day_first_in_a_spanish_document(self) -> None:
        """``7/12`` is 7 December, and the note says day/month."""
        text = "Semestre de otoño 2026\nTarea 6 – entrega 7/12 a las 23:59\n"
        found = suggest("Tarea 6 – entrega 7/12 a las 23:59", text, None, None)
        assert found is not None
        self.assertEqual(found[0], "2026-12-07T23:59")
        self.assertIn("read as day/month", found[1])

    def test_numeric_dates_stay_month_first_in_english(self) -> None:
        """``7/12`` in an English document is July 12, as before."""
        text = "Fall 2026\nProject 6 is due 7/12\n"
        found = suggest("Project 6 is due 7/12", text, None, None)
        self.assertIsNone(found)  # July is outside the fall term: no guess
        text = "Summer 2026\nProject 6 is due 7/12\n"
        found = suggest("Project 6 is due 7/12", text, None, None)
        assert found is not None
        self.assertEqual(found[0], "2026-07-12")
        self.assertIn("read as month/day", found[1])

    def test_a_full_spanish_date_anchors_a_yearless_one(self) -> None:
        """``7 de diciembre de 2026`` elsewhere dates ``14 de diciembre``."""
        text = (
            "Tarea 1 – entrega el 7 de diciembre de 2026\n"
            "Tarea 2 – entrega el 14 de diciembre\n"
        )
        self.assertEqual(
            self.pick("Tarea 2 – entrega el 14 de diciembre", text), "2026-12-14"
        )

    def test_add_suggestions_fills_the_draft_and_never_changes_due(self) -> None:
        """End to end through the extractor."""
        document = (
            "Curso: Cálculo II\nSemestre de otoño 2026\n\n"
            "Tarea 5 – entrega el 29 de noviembre\n"
        )
        rows = extract([document], "Paste")
        add_suggestions(rows, [document], None, None)
        self.assertEqual(rows[0]["due"], "")
        self.assertEqual(rows[0]["suggested_due"], "2026-11-29")
        self.assertTrue(rows[0]["needs_date_review"])


class ReviewRegressionTests(unittest.TestCase):
    """Findings from the pull request review, each with the input that failed."""

    def test_trabajo_final_singular_and_plural(self) -> None:
        """``Trabajo final`` and ``Trabajos finales`` name work."""
        for title in ("Trabajo final", "Trabajos finales", "Trabajo práctico"):
            with self.subTest(title=title):
                found = one(f"{title} el 18 de diciembre de 2026 a las 15:00")
                self.assertEqual(found["title"], title)
                self.assertEqual(found["due"], "2026-12-18T15:00")

    def test_a_numbered_entrega_before_the_date_keeps_its_title(self) -> None:
        """``Entrega 3 el 7 de diciembre`` is titled ``Entrega 3``."""
        found = one("Entrega 3 el 7 de diciembre de 2026 a las 17:00")
        self.assertEqual(found["title"], "Entrega 3")
        self.assertEqual(found["due"], "2026-12-07T17:00")
        cue = one("Tarea 6 – entrega 7 de diciembre de 2026 a las 17:00")
        self.assertEqual(cue["title"], "Tarea 6")

    def test_a_postponed_assignment_keeps_its_new_deadline(self) -> None:
        """``pospuesta`` is not ``cancelada``."""
        found = one(
            "Tarea 4 pospuesta – entrega el 14 de diciembre de 2026 a las 23:59"
        )
        self.assertEqual(found["title"], "Tarea 4 pospuesta")
        self.assertEqual(found["due"], "2026-12-14T23:59")
        english = extract(["Project 1 pospuesto – due Dec 7, 2026 at 5 PM\n"], "x")
        self.assertEqual([r["due"] for r in english], ["2026-12-07T17:00"])

    def test_an_hours_suffix_cut_from_a_quote_still_sees_the_zone(self) -> None:
        """``17:00 hrs EST`` after a quote that stops at ``17:00`` is zoned."""
        document = (
            f"{COURSE}Tarea 1 – entrega el 7 de diciembre de 2026 a las 17:00 hrs EST\n"
        )
        item = {
            "title": "Tarea 1",
            "course": "Estadística Aplicada",
            "source_quote": "Tarea 1 – entrega el 7 de diciembre de 2026 a las 17:00",
            "due_text": "7 de diciembre de 2026 a las 17:00",
        }
        found, _ = ground([item], [document], "Paste", None)
        self.assertEqual(found[0]["due"], "")
        found, _ = ground([item], [document], "Paste", "America/Chicago")
        self.assertEqual(found[0]["due"], "2026-12-07T16:00")

    def test_a_yearless_month_first_date_vetoes_day_first(self) -> None:
        """``11/25`` has no month 25; ``5/20 puntos`` is a score, not a date."""
        self.assertFalse(
            reads_day_first(f"{COURSE}Tarea 3 – entrega 11/25 a las 18:30")
        )
        self.assertTrue(
            reads_day_first(f"{COURSE}Tarea 3 – entrega 7/12 a las 18:30\n5/20 puntos")
        )

    def test_autumn_and_otono_are_one_term(self) -> None:
        """Equivalent names in one document do not make the term ambiguous."""
        self.assertEqual(term_of("Autumn 2026\nOtoño 2026"), ("autumn", 2026))
        self.assertEqual(term_of("Otoño 2026\nAutumn 2026"), ("autumn", 2026))
        self.assertEqual(term_of("Otoño 2026\nFall 2026"), ("fall", 2026))
        self.assertIsNone(term_of("Autumn 2026\nPrimavera 2027"))
        self.assertEqual(term_of("Autumn 2026"), ("autumn", 2026))

    def test_a_spanish_anchor_counts_in_a_mixed_document(self) -> None:
        """A stated Spanish year dates a yearless Spanish date nearby."""
        text = "Homework 1 due 7 de diciembre de 2026\nHomework 2 due 14 de diciembre\n"
        found = suggest("Homework 2 due 14 de diciembre", text, date(2027, 12, 1), None)
        assert found is not None
        self.assertEqual(found[0], "2026-12-14")

    def test_an_english_dec_date_is_still_not_an_anchor(self) -> None:
        """``7 Dec 2026`` does not become an anchor (English behaviour kept)."""
        text = "Homework 1 due 7 Nov 2026\nHomework 2 due Dec 14\n"
        found = suggest("Homework 2 due Dec 14", text, date(2027, 12, 1), None)
        assert found is not None
        self.assertEqual(found[0], "2027-12-14")

    def test_a_weight_statement_headed_evaluacion_is_read(self) -> None:
        """``Evaluación continua: 40%`` is a weight; ``Evaluación`` is a heading."""
        self.assertEqual(
            {
                w["category"]: w["percent"]
                for w in extract_weights(["Evaluación continua: 40%\n"])
            },
            {"Evaluación continua": 40},
        )
        self.assertEqual(
            {
                w["category"]: w["percent"]
                for w in extract_weights(["Evaluación\n30 % Tareas\n"])
            },
            {"Tareas": 30},
        )

    def test_the_english_plural_finales_still_matches_finale(self) -> None:
        """``Finales`` is not mapped to ``final``."""
        weights = extract_weights(["Finales: 10%\n"])
        self.assertIsNotNone(match_category("Finale 1", weights))


class EnglishUnchangedTests(unittest.TestCase):
    """Spanish word lists must not change how English text is read."""

    def read(self, text: str) -> dict[str, float]:
        """Return ``{category: percent}`` read from ``text``."""
        return {w["category"]: w["percent"] for w in extract_weights([text])}

    def test_single_letter_part_labels_are_categories(self) -> None:
        """``Part Y`` and ``E portfolio`` are English names, not Spanish words."""
        self.assertEqual(
            self.read("Part A 10%\nPart Y 20%\n"), {"Part A": 10, "Part Y": 20}
        )
        self.assertEqual(self.read("E portfolio 15%\n"), {"E portfolio": 15})

    def test_english_policy_words_still_read_as_before(self) -> None:
        """``no`` and ``si`` inside a category are not Spanish policy words."""
        self.assertEqual(self.read("Quizzes, no makeups: 10%\n"), {"no makeups": 10})
        self.assertEqual(self.read("Si 10%\n"), {"Si": 10})

    def test_english_plurals_ending_in_ales_and_enes_are_not_stemmed(self) -> None:
        """``rationales`` stays a plural of ``rationale``; ``genes`` of ``gene``."""
        weights = extract_weights(["Design rationales: 10%\n"])
        found = match_category("Design rationale 2", weights)
        self.assertIsNotNone(found)
        self.assertEqual(tokens("genes"), ["gene"])
        self.assertEqual(tokens("locales"), ["locale"])

    def test_spanish_month_abbreviations_are_still_department_codes(self) -> None:
        """``ENE 101`` and ``DIC 205`` set the course in an English document."""
        rows = extract(
            ["ENE 101 Intro to Energy\nHomework 1 due Nov 29, 2026 at 5 PM\n"], "x"
        )
        self.assertEqual(rows[0]["course"], "ENE 101")

    def test_an_english_schedule_for_a_spanish_course_stays_month_first(self) -> None:
        """Spanish chapter titles do not make ``10/6/2026`` day-first."""
        document = (
            "Spanish 101 schedule\n"
            "1 | 9/8/2026 | Capítulo 1: La familia y los amigos | Tarea 1\n"
            "2 | 9/15/2026 | Capítulo 2: La casa y el barrio | Tarea 2\n"
            "3 | 9/22/2026 | Capítulo 3: La comida y las bebidas | Tarea 3\n"
            "Composición 1 due 10/6/2026 at 11:59 PM.\n"
            "Composición 2 is due on the last day of the unit and late work is "
            "not accepted for this course.\n"
        )
        rows = extract([document], "Paste")
        found = [r for r in rows if r["title"].startswith("Composición 1")]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["due"], "")
        self.assertIn("Numeric date order is ambiguous", found[0]["note"])


if __name__ == "__main__":
    unittest.main()
