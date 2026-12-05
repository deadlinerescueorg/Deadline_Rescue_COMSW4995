"""Plan explanations in Spanish: same facts, no English left, English unchanged.

Every explanation function takes ``lang``. These tests build small requests
(Spanish titles, so any English in the output is the server's own), check the
Spanish wording keeps the numbers, dates and times of the English one, and
that leaving ``lang`` out still gives the original English.
"""

import re
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from scheduling.explain import (
    STATUS_TEXT,
    duration_words,
    explain_changes,
    explain_head_starts,
    explain_infeasible,
    explain_order,
    explain_rest,
    explain_spacing,
    explain_triage,
    explain_waiting,
    local_label,
    local_range,
    status_text,
)
from scheduling.models import (
    MealWindow,
    RestRules,
    ScheduleRequest,
    Session,
    Task,
    TaskKind,
)
from scheduling.replan import MovedSession, PlanDiff
from scheduling.solver import SolveStatus, solve_schedule
from scheduling.wording import join_es

ZONE = "America/New_York"
NEW_YORK = ZoneInfo(ZONE)
SATURDAY = 5
SUNDAY = 6
TITLES = {"essay": "Ensayo", "lab": "Informe", "quiz": "Prueba", "exam": "Parcial"}
# The status sentences as written before Spanish support, kept as literals so
# a change to the English wording fails here instead of comparing with itself.
ORIGINAL_STATUS_TEXT: dict[SolveStatus, str] = {
    SolveStatus.FEASIBLE: "A complete schedule passed independent validation.",
    SolveStatus.OPTIMAL: (
        "A complete schedule passed independent validation and keeps as many "
        "earlier study blocks as possible."
    ),
    SolveStatus.TRIAGE: (
        "This plan leaves some confirmed work unplanned. It passed independent "
        "validation and plans as much as the solver found room for, most "
        "important first; the work it leaves out is listed."
    ),
    SolveStatus.INFEASIBLE: "The solver proved that the confirmed work cannot fit.",
    SolveStatus.UNRESOLVED: (
        "The solver ran out of time before finding a schedule. This does not "
        "prove that the work cannot fit; nothing was changed."
    ),
    SolveStatus.SOLVER_ERROR: "The solver failed unexpectedly; nothing was changed.",
    SolveStatus.INVALID_PLAN: (
        "The solver's schedule failed independent validation, so it was "
        "discarded and nothing was changed."
    ),
}
# Words that only appear when English server text leaked into Spanish output.
ENGLISH = re.compile(
    r"\b(the|and|is|are|your|hours?|minutes?|due|before|after|from|to|"
    r"AM|PM|Mon|Tue|Wed|Thu|Fri|Sat|Sun|Dec|Nov|rest|study|plan again)\b"
)


def local(day: int, hour: int, minute: int = 0, month: int = 12) -> datetime:
    """Return a New York wall-clock time in 2026 as a UTC instant."""
    return datetime.combine(
        date(2026, month, day), time(hour, minute), NEW_YORK
    ).astimezone(UTC)


def weekend(minutes: int = 360, rest: RestRules | None = None) -> ScheduleRequest:
    """An essay due Monday Dec 7, 5 PM, planned from Saturday 9 AM, 4 h a day."""
    return ScheduleRequest(
        start_date=date(2026, 12, 5),
        timezone=ZONE,
        now=local(5, 9),
        tasks=(Task("essay", local(7, 17), minutes),),
        daily_max_minutes=240,
        rest=rest or RestRules(days_off=(SUNDAY,)),
    )


# A clock time or range: 12-hour in English, 24-hour in Spanish.
CLOCK = re.compile(r"\d{1,2}:\d{2}(?:-\d{1,2}:\d{2})?(?:\s?[AP]M)?|\d{1,2}\s?[AP]M")


def numbers(text: str) -> list[str]:
    """Return the digits runs of ``text`` (counts, dates), clock times aside.

    Spanish shows 24-hour times, so the two languages' clock digits differ.
    """
    return re.findall(r"\d+", CLOCK.sub("", text))


class SpanishCase(unittest.TestCase):
    """Shared assertion for Spanish output."""

    def assert_spanish(self, spanish: str, english: str) -> None:
        """Spanish differs, keeps every number, and has no English left."""
        self.assertNotEqual(spanish, english)
        self.assertEqual(sorted(numbers(spanish)), sorted(numbers(english)))
        self.assertIsNone(ENGLISH.search(spanish), spanish)


class FormatTests(SpanishCase):
    """Durations, dates and times read naturally in Spanish."""

    def test_durations(self) -> None:
        """Hours and minutes in Spanish words, singular for one."""
        self.assertEqual(duration_words(150, lang="es"), "2 horas y 30 minutos")
        self.assertEqual(duration_words(60, lang="es"), "1 hora")
        self.assertEqual(duration_words(1, lang="es"), "1 minuto")
        self.assertEqual(duration_words(1020, lang="es"), "17 horas")
        # English stays as it was.
        self.assertEqual(duration_words(150), "2 hours 30 minutes")

    def test_labels_and_ranges(self) -> None:
        """Weekday and month abbreviations, a 24-hour clock, same numbers."""
        morning = datetime(2026, 12, 11, 14, tzinfo=UTC)
        self.assertEqual(local_label(morning, ZONE, lang="es"), "vie 11 dic, 09:00")
        start = datetime(2026, 12, 11, 15, tzinfo=UTC)
        within = Session("a", start, start + timedelta(hours=1))
        self.assertEqual(
            local_range(within, ZONE, lang="es"), "vie 11 dic, 10:00-11:00"
        )
        across = Session("a", start, start + timedelta(hours=4))
        self.assertEqual(
            local_range(across, ZONE, lang="es"), "vie 11 dic, 10:00-14:00"
        )

    def test_spanish_lists_use_y_and_e(self) -> None:
        """``y`` joins the last item, ``e`` before an "i" sound."""
        self.assertEqual(join_es(["a"]), "a")
        self.assertEqual(join_es(["a", "b", "c"]), "a, b y c")
        self.assertEqual(join_es(["Física", "Inglés"]), "Física e Inglés")
        self.assertEqual(join_es(["Física", "Historia"]), "Física e Historia")
        self.assertEqual(join_es(["agua", "hielo"]), "agua y hielo")
        self.assertEqual(join_es([]), "")

    def test_every_status_has_spanish_text(self) -> None:
        """Each solver outcome reads in Spanish; English keeps its wording."""
        for status in SolveStatus:
            english = status_text(status)
            self.assertEqual(english, ORIGINAL_STATUS_TEXT[status])
            self.assertEqual(STATUS_TEXT[status], ORIGINAL_STATUS_TEXT[status])
            self.assert_spanish(status_text(status, lang="es"), english)


class RestTests(SpanishCase):
    """Rest summaries, borrowed rest and the infeasible offer."""

    def test_protected_rest_names_every_rule(self) -> None:
        """One calm line with days, meals and study-hour bounds."""
        rules = RestRules(
            days_off=(SATURDAY, SUNDAY),
            meals=(MealWindow(time(12), time(13)), MealWindow(time(18), time(19))),
            no_study_after=time(22),
            no_study_before=time(8, 30),
        )
        request = weekend(minutes=60, rest=rules)
        (line,) = explain_rest(request, (), lang="es")
        self.assertEqual(
            line,
            "Tu descanso está protegido: sábados y domingos libres, 12:00-13:00 "
            "y 18:00-19:00 reservados para comer, sin estudiar antes de "
            "las 08:30 y sin estudiar después de las 22:00.",
        )
        (english,) = explain_rest(request, ())
        self.assertTrue(english.startswith("Your rest is protected: Saturdays"))

    def test_one_meal_and_one_oclock(self) -> None:
        """A single meal is singular; one o'clock takes ``la``."""
        rules = RestRules(
            meals=(MealWindow(time(11), time(13)),), no_study_after=time(13)
        )
        (line,) = explain_rest(weekend(rest=rules), (), lang="es")
        self.assertIn("11:00-13:00 reservado para comer", line)
        self.assertIn("después de la 13:00", line)

    def test_borrowed_rest(self) -> None:
        """Allowed once: how much rest time was used, and where."""
        rules = RestRules(days_off=(SUNDAY,), meals=(MealWindow(time(12), time(13)),))
        request = weekend(rest=rules)
        allowed = replace(request, rest_allowed_once=True)
        lunch = Session("essay", local(5, 11), local(5, 13))
        (line,) = explain_rest(allowed, (lunch,), lang="es")
        self.assertIn("1 hora de tu tiempo de descanso (12:00-13:00, para comer)", line)
        (english,) = explain_rest(allowed, (lunch,))
        self.assert_spanish(line, english)
        late = Session("essay", local(5, 23, 45), local(6, 0, 15))
        (line,) = explain_rest(allowed, (late,), lang="es")
        self.assertIn("(el domingo, tu día libre)", line)
        self.assertEqual(
            explain_rest(allowed, (), lang="es"),
            ["Al final, este plan no necesitó nada de tu tiempo de descanso."],
        )

    def test_infeasible_because_of_rest(self) -> None:
        """Ten hours with Sunday off: the offer reads in Spanish."""
        request = weekend(minutes=600)
        spanish = explain_infeasible(request, TITLES, lang="es")
        english = explain_infeasible(request, TITLES)
        self.assertIn("domingos libres", spanish)
        self.assertIn("2 horas de tu tiempo de descanso", spanish)
        self.assertIn("solo por esta vez", spanish)
        self.assert_spanish(spanish, english)

    def test_infeasible_without_rest(self) -> None:
        """Plain capacity: how much more time would be needed."""
        request = weekend(minutes=900, rest=RestRules())
        spanish = explain_infeasible(request, TITLES, lang="es")
        self.assertIn("Habría que liberar cerca de", spanish)
        self.assert_spanish(spanish, explain_infeasible(request, TITLES))

    def test_triage(self) -> None:
        """What fits, what is cut short, and why, in Spanish."""
        request = weekend(minutes=600)
        result = solve_schedule(request, triage=True)
        spanish = explain_triage(request, result.shortfalls, TITLES, lang="es")
        english = explain_triage(request, result.shortfalls, TITLES)
        self.assertIn("Te cuento por qué", spanish)
        self.assertIn("Ensayo recibe", spanish)
        self.assert_spanish(spanish, english)
        self.assertEqual(explain_triage(request, (), TITLES, lang="es"), "Todo cabe.")


class ChangeTests(SpanishCase):
    """Replan change lines name the rule that moved a block."""

    def test_moves_adds_and_removes(self) -> None:
        """Each kind of change reads in Spanish with the same times."""
        rules = RestRules(
            days_off=(SUNDAY,),
            meals=(MealWindow(time(12), time(13)),),
            no_study_after=time(21),
        )
        request = weekend(minutes=60, rest=rules)
        lunch = Session("essay", local(7, 12), local(7, 12, 30))
        late = Session("essay", local(7, 21), local(7, 21, 30))
        sunday = Session("essay", local(6, 10), local(6, 10, 30))
        new = Session("essay", local(7, 9), local(7, 9, 30))
        later = Session("essay", local(7, 10), local(7, 10, 30))
        latest = Session("essay", local(7, 11), local(7, 11, 30))
        diff = PlanDiff(
            moved=(
                MovedSession(lunch, new),
                MovedSession(late, later),
                MovedSession(sunday, latest),
            ),
            added=(Session("lab", local(7, 14), local(7, 15)),),
            removed=(Session("quiz", local(5, 14), local(5, 15)),),
        )
        spanish = explain_changes(diff, request, TITLES, lang="es")
        english = explain_changes(diff, request, TITLES)
        self.assertEqual(len(spanish), len(english))
        self.assertIn("12:00-13:00 está reservado para comer", spanish[0])
        self.assertIn("no estudias después de las 21:00", spanish[1])
        self.assertIn("el domingo es tu día libre, así que se movió del", spanish[2])
        self.assertTrue(spanish[3].startswith("Informe: se agregó el lun 7 dic"))
        self.assertTrue(spanish[4].startswith("Prueba: se quitó el sáb 5 dic"))
        for line_es, line_en in zip(spanish, english, strict=True):
            self.assert_spanish(line_es, line_en)

    def test_other_reasons(self) -> None:
        """Busy time and other changes have their own Spanish reasons."""
        request = weekend(minutes=60, rest=RestRules())
        early = Session("essay", local(7, 9), local(7, 9, 30))
        later = Session("essay", local(7, 10), local(7, 10, 30))
        (line,) = explain_changes(
            PlanDiff(moved=(MovedSession(early, later),)), request, {}, lang="es"
        )
        self.assertEqual(
            line,
            "Sesión de estudio: se movió del lun 7 dic, 09:00-09:30 al lun 7 "
            "dic, 10:00-10:30 porque otros cambios necesitaban ese tiempo.",
        )


class PlanLineTests(SpanishCase):
    """Head starts, exam spacing, stage order and waiting steps."""

    def test_head_start_and_spacing(self) -> None:
        """A paper due after the window and an exam inside it."""
        request = ScheduleRequest(
            start_date=date(2026, 12, 1),
            timezone=ZONE,
            now=local(1, 9),
            tasks=(
                Task("essay", local(30, 17), 1200),
                Task("exam", local(8, 9), 240, kind=TaskKind.EXAM),
            ),
        )
        result = solve_schedule(request)
        head_es = explain_head_starts(request, result.sessions, TITLES, lang="es")
        head_en = explain_head_starts(request, result.sessions, TITLES)
        self.assertTrue(head_es)
        self.assertTrue(head_es[0].startswith("Un adelanto para Ensayo, que vence el"))
        for es, en in zip(head_es, head_en, strict=True):
            self.assert_spanish(es, en)
        spacing_es = explain_spacing(request, result.sessions, TITLES, lang="es")
        spacing_en = explain_spacing(request, result.sessions, TITLES)
        self.assertTrue(spacing_es)
        self.assertTrue(spacing_es[0].startswith("El repaso de Parcial"))
        for es, en in zip(spacing_es, spacing_en, strict=True):
            self.assert_spanish(es, en)

    def test_order_and_waiting(self) -> None:
        """Chains, single links and held-back steps."""
        request = ScheduleRequest(
            start_date=date(2026, 12, 1),
            timezone=ZONE,
            now=local(1, 9),
            tasks=(
                Task("lab", local(4, 17), 60),
                Task("essay", local(6, 17), 60, prerequisite_ids=("lab",)),
                Task("quiz", local(7, 17), 60, prerequisite_ids=("essay",)),
            ),
        )
        result = solve_schedule(request)
        order = explain_order(request, result.sessions, TITLES, lang="es")
        self.assertEqual(
            order,
            [
                "En orden: Informe, luego Ensayo, luego Prueba. Cada paso empieza "
                "cuando está previsto que termine el anterior."
            ],
        )
        (waiting,) = explain_waiting(["lab", "essay"], TITLES, lang="es")
        self.assertTrue(waiting.startswith("Lo que sigue, cuando termines"))
        self.assertIn("Informe y Ensayo", waiting)
        self.assertIsNone(ENGLISH.search(waiting))

    def test_links_to_several(self) -> None:
        """A task after two others uses the plural verb."""
        request = ScheduleRequest(
            start_date=date(2026, 12, 1),
            timezone=ZONE,
            now=local(1, 9),
            tasks=(
                Task("lab", local(4, 17), 60),
                Task("quiz", local(4, 17), 60),
                Task("essay", local(6, 17), 60, prerequisite_ids=("lab", "quiz")),
            ),
        )
        result = solve_schedule(request)
        (line,) = explain_order(request, result.sessions, TITLES, lang="es")
        self.assertEqual(
            line,
            "Ensayo empieza cuando está previsto que terminen Informe y Prueba.",
        )


if __name__ == "__main__":
    unittest.main()
