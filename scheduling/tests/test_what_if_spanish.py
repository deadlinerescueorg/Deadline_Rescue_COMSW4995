"""The what-if summary in Spanish: same facts as English, no English left."""

import re
import unittest
from datetime import UTC, datetime, timedelta

from scheduling.models import Importance, Session
from scheduling.replan import MovedSession, PlanDiff
from scheduling.validation import TaskShortfall
from scheduling.whatif import NOT_SOLVED, WhatIfFacts, what_if_summary

ZONE = "America/New_York"
LAB = "lab"
QUIZ = "quiz"
TITLES = {LAB: "Laboratorio 4", QUIZ: "Prueba"}
# Words that only appear when English server text leaked into the Spanish.
ENGLISH = re.compile(
    r"\b(This|would|the|and|is|are|on|from|to|session|sessions|AM|PM|"
    r"Mon|Tue|Wed|Thu|Fri|Sat|Sun|Nov|Dec|Everything|plan again)\b"
)


def block(task_id: str, day: int, hour: int, minutes: int = 30) -> Session:
    """A session on a day of November 2026 at a New York hour (EST is UTC-5)."""
    start = datetime(2026, 11, day, hour + 5, tzinfo=UTC)
    return Session(task_id, start, start + timedelta(minutes=minutes))


def short(task_id: str, planned: int, remaining: int) -> TaskShortfall:
    """A task cut short: ``planned`` of its ``remaining`` minutes."""
    return TaskShortfall(
        task_id, Importance.NORMAL, remaining, planned, (remaining - planned) // 30
    )


class WhatIfSpanishTests(unittest.TestCase):
    """Each kind of summary reads naturally in Spanish."""

    def both(self, facts: WhatIfFacts) -> tuple[str, str]:
        """Return the Spanish and English summaries of ``facts``."""
        return what_if_summary(facts, lang="es"), what_if_summary(facts)

    def assert_spanish(self, spanish: str, english: str) -> None:
        """Spanish differs, keeps every number, and has no English left."""
        self.assertNotEqual(spanish, english)
        # Clock times are 12-hour in English and 24-hour in Spanish.
        clock = re.compile(r"\d{1,2}:\d{2}|\d{1,2}\s?[AP]M")
        self.assertEqual(
            sorted(re.findall(r"\d+", clock.sub("", spanish))),
            sorted(re.findall(r"\d+", clock.sub("", english))),
        )
        self.assertIsNone(ENGLISH.search(spanish), spanish)

    def test_additions_and_a_move(self) -> None:
        """Added sessions are counted by day; a move names both times."""
        changes = PlanDiff(
            moved=(MovedSession(block(LAB, 27, 15), block(LAB, 28, 10)),),
            added=(block(QUIZ, 26, 9, 60), block(QUIZ, 26, 14, 30)),
        )
        spanish, english = self.both(WhatIfFacts("fits", changes, ZONE, TITLES))
        self.assertEqual(
            spanish,
            "Con este cambio, se agregarían 2 sesiones (jue) y Laboratorio 4 "
            "pasaría del vie 15:00 al sáb 10:00. Todo sigue a tiempo.",
        )
        self.assert_spanish(spanish, english)

    def test_one_session_dated_moves_and_counted_moves(self) -> None:
        """Singular agreement, dated moves on the same weekday, extra moves."""
        first = block(QUIZ, 26, 9)
        changes = PlanDiff(
            added=(first,),
            moved=(
                MovedSession(block(LAB, 20, 15, 30), block(LAB, 27, 9)),
                MovedSession(block(QUIZ, 21, 9), block(QUIZ, 28, 11)),
                MovedSession(block(QUIZ, 22, 9), block(QUIZ, 29, 16)),
            ),
            removed=(block(LAB, 30, 9),),
        )
        spanish, english = self.both(WhatIfFacts("fits", changes, ZONE, TITLES))
        self.assertIn("se agregaría 1 sesión (jue)", spanish)
        self.assertIn("del vie 20 nov, 15:00 al vie 27 nov, 09:00", spanish)
        self.assertIn("se movería 1 sesión más", spanish)
        self.assertIn("se quitaría 1 sesión (lun)", spanish)
        self.assert_spanish(spanish, english)

    def test_triage_and_left_out_work(self) -> None:
        """What would give, and work due before the window, in Spanish."""
        facts = WhatIfFacts(
            "triage",
            PlanDiff(),
            ZONE,
            TITLES,
            shortfalls=(short(LAB, 0, 120), short(QUIZ, 60, 150)),
            excluded=(LAB,),
        )
        spanish, english = self.both(facts)
        self.assertEqual(
            spanish,
            "Este cambio no movería nada de tu plan. Algo tendría que quedar "
            "fuera: Laboratorio 4 quedaría fuera y Prueba recibiría 1 hora de un "
            "total de 2 horas y 30 minutos. Laboratorio 4 vence antes del primer "
            "día de tu plan, así que no está en él.",
        )
        self.assert_spanish(spanish, english)

    def test_no_baseline_and_fits_with_excluded(self) -> None:
        """Without an approved plan, the plan is described by its size."""
        facts = WhatIfFacts(
            "fits",
            None,
            ZONE,
            TITLES,
            sessions=(block(LAB, 26, 9),),
            has_baseline=False,
            excluded=(LAB, QUIZ),
        )
        spanish, english = self.both(facts)
        self.assertTrue(
            spanish.startswith(
                "Todavía no tienes un plan aprobado con el cual comparar. Con "
                "este cambio, tu plan tendría 1 sesión. Todo lo de este plan cabría."
            )
        )
        self.assertIn("Laboratorio 4 y Prueba vencen antes", spanish)
        self.assert_spanish(spanish, english)

    def test_unresolved_and_infeasible(self) -> None:
        """The honest "can't tell" and "won't fit" sentences."""
        spanish, english = self.both(WhatIfFacts("unresolved", None, ZONE, TITLES))
        self.assertEqual(english, NOT_SOLVED)
        self.assert_spanish(spanish, english)
        spanish, english = self.both(WhatIfFacts("infeasible", None, ZONE, TITLES))
        self.assert_spanish(spanish, english)
        self.assertTrue(spanish.endswith("No se cambió nada."))


if __name__ == "__main__":
    unittest.main()
