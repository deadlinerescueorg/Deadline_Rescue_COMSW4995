"""The weekly recap in Spanish: same numbers, calm words, English unchanged."""

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

from fastapi.testclient import TestClient

from intake.api import COOKIE_NAME
from scheduling.api import app
from scheduling.plan_store import PlanStore
from scheduling.recap import build_recap
from scheduling.recap_copy import (
    QUIET_WEEK,
    WeekStats,
    compose,
    duration,
    slipped_note,
)
from scheduling.texts_recap import RECAP

TASK = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
NOW = datetime(2026, 12, 13, 12, tzinfo=UTC)
# Words that would mean a sentence was left in English.
ENGLISH_WORDS = (
    " the ",
    "week",
    "studied",
    "across",
    "hour",
    "minute",
    "session",
    "assignment",
    "deadline",
    "your",
    "plan already",
    "normal;",
)


class SpanishCopyTests(unittest.TestCase):
    """The pure sentence builders."""

    BASE: ClassVar[WeekStats] = WeekStats(
        minutes=540,
        days=5,
        streak=3,
        planned=6,
        done=4,
        partly=1,
        missed=2,
        finished=3,
        deadlines_met=2,
    )

    def test_durations(self) -> None:
        """Minutes, hours and mixed times with the right plurals."""
        self.assertEqual(duration(45, lang="es"), "45 minutos")
        self.assertEqual(duration(1, lang="es"), "1 minuto")
        self.assertEqual(duration(60, lang="es"), "1 hora")
        self.assertEqual(duration(540, lang="es"), "9 horas")
        self.assertEqual(duration(150, lang="es"), "2 horas y 30 minutos")
        self.assertEqual(duration(61, lang="es"), "1 hora y 1 minuto")

    def test_english_durations_unchanged(self) -> None:
        """The default stays English."""
        self.assertEqual(duration(45), "45 minutes")
        self.assertEqual(duration(90), "1 hour 30 minutes")
        self.assertEqual(duration(90, lang="en"), duration(90))

    def test_message_and_details(self) -> None:
        """Numbers carry over; wording is Spanish and warm."""
        text = compose(self.BASE, "more", None, lang="es")
        self.assertEqual(
            text["message"],
            "Esta semana estudiaste 9 horas en 5 días y terminaste 3 tareas."
            " Eso es un progreso real.",
        )
        self.assertEqual(
            text["details"],
            [
                "Cumpliste 4 de 6 sesiones planeadas, y 1 a medias.",
                "2 fechas de entrega cumplidas.",
                "Es más que la semana pasada.",
            ],
        )

    def test_singular_forms(self) -> None:
        """One day, one task, one session, one deadline."""
        stats = replace(
            self.BASE,
            minutes=60,
            days=1,
            finished=1,
            planned=1,
            done=1,
            partly=0,
            deadlines_met=1,
        )
        text = compose(stats, "similar", None, lang="es")
        self.assertIn("1 hora en 1 día y terminaste 1 tarea.", text["message"])
        self.assertEqual(text["details"][0], "Cumpliste 1 de 1 sesión planeada.")
        self.assertEqual(text["details"][1], "1 fecha de entrega cumplida.")

    def test_label_and_quiet_week(self) -> None:
        """A custom label leads the sentence; a quiet week is gentle."""
        text = compose(self.BASE, None, None, "La semana pasada", lang="es")
        self.assertTrue(text["message"].startswith("La semana pasada estudiaste"))
        quiet = compose(replace(self.BASE, minutes=0), "more", None, lang="es")
        self.assertEqual(
            quiet["message"],
            "Una semana tranquila. Cuando quieras, tu plan está aquí.",
        )
        self.assertNotEqual(quiet["message"], QUIET_WEEK)
        self.assertEqual((quiet["details"], quiet["note"]), ([], None))

    def test_slipped_note_kinds(self) -> None:
        """No number, singular or plural agreement, and still normal."""
        self.assertIsNone(slipped_note(0, lang="es"))
        one = slipped_note(1, lang="es")
        few = slipped_note(3, lang="es")
        many = slipped_note(9, lang="es")
        notes = {"Una sesión quedó": one, "Un par de sesiones quedaron": few}
        notes["Algunas sesiones quedaron"] = many
        for start, note in notes.items():
            self.assertIsNotNone(note)
            text = note or ""
            self.assertTrue(text.startswith(start), text)
            self.assertIn("normal", text)
            self.assertNotRegex(text, r"\d")
        self.assertEqual(
            slipped_note(2),
            "A couple of sessions slipped — that's normal; your plan already adjusted.",
        )

    def test_suggestion_names_the_day_in_spanish(self) -> None:
        """The lighter day is a Spanish weekday."""
        text = compose(self.BASE, None, date(2026, 12, 15), lang="es")
        self.assertEqual(
            text["suggestion"], "La próxima semana se ve más ligera el martes."
        )

    def test_no_english_left_over(self) -> None:
        """Sweep the inputs: nothing reads as English."""
        for minutes in (0, 20, 61, 540):
            for missed in (0, 1, 3, 9):
                for comparison in (None, "more", "similar"):
                    stats = replace(self.BASE, minutes=minutes, missed=missed)
                    text = compose(stats, comparison, date(2026, 12, 14), lang="es")
                    words = " ".join(
                        [
                            text["message"],
                            *text["details"],
                            text["note"] or "",
                            text["suggestion"] or "",
                        ]
                    ).lower()
                    for english in ENGLISH_WORDS:
                        self.assertNotIn(english, f" {words} ")

    def test_english_default_unchanged(self) -> None:
        """Explicit English equals the default, with the original wording."""
        default = compose(self.BASE, "more", date(2026, 12, 15))
        explicit = compose(self.BASE, "more", date(2026, 12, 15), lang="en")
        self.assertEqual(default, explicit)
        self.assertEqual(
            default["message"],
            "This week you studied 9 hours across 5 days and finished 3 assignments."
            " That's real progress.",
        )
        self.assertEqual(default["suggestion"], "Next week looks lighter on Tuesday.")

    def test_catalog_parity(self) -> None:
        """Both languages define the same keys."""
        self.assertEqual(set(RECAP.en), set(RECAP.es))


class SpanishBuildRecapTests(unittest.TestCase):
    """``build_recap`` with ``lang``."""

    def setUp(self) -> None:
        """Fresh databases and one saved task."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(folder.name) / "w.sqlite3"),
            DEADLINE_PLAN_DB=str(Path(folder.name) / "p.sqlite3"),
        )
        env.start()
        self.addCleanup(env.stop)
        client = TestClient(app)
        self.addCleanup(client.close)
        client.post(
            "/api/intake/confirm",
            json={
                "timezone": "America/New_York",
                "tasks": [
                    {
                        "id": TASK,
                        "title": "Lab report",
                        "course": "CHEM 101",
                        "due": "2026-12-10T23:00:00",
                        "minutes": 60,
                        "priority": "normal",
                        "source": "a.pdf",
                        "page": 1,
                        "excerpt": "Submit it.",
                    }
                ],
            },
        ).raise_for_status()
        self.owner = client.cookies[COOKIE_NAME]
        self.store = PlanStore(Path(os.environ["DEADLINE_PLAN_DB"]))

    def log(self, minutes: int, when: datetime) -> None:
        """Insert a work entry (with its own entry id) into the intake store."""
        with closing(sqlite3.connect(os.environ["DEADLINE_DB"])) as db, db:
            db.execute(
                "INSERT INTO intake_work(owner,entry,task,minutes,recorded)"
                " VALUES (?,?,?,?,?)",
                (self.owner, when.isoformat(), TASK, minutes, when.isoformat()),
            )

    def test_labels_and_quiet_week(self) -> None:
        """The quiet message is Spanish for the current week."""
        recap = build_recap(
            self.owner, self.store, now=NOW, timezone="America/New_York", lang="es"
        )
        self.assertTrue(recap["quiet"])
        self.assertEqual(
            recap["message"],
            "Una semana tranquila. Cuando quieras, tu plan está aquí.",
        )

    def test_week_labels(self) -> None:
        """This, last and any other week are named in Spanish."""
        self.log(60, datetime(2026, 12, 8, 15, tzinfo=UTC))
        self.log(30, datetime(2026, 12, 1, 15, tzinfo=UTC))
        self.log(30, datetime(2026, 11, 10, 15, tzinfo=UTC))
        starts = {
            "2026-12-07": "Esta semana estudiaste",
            "2026-11-30": "La semana pasada estudiaste",
            "2026-11-09": "Esa semana estudiaste",
        }
        for monday, start in starts.items():
            recap = build_recap(
                self.owner,
                self.store,
                now=NOW,
                week=date.fromisoformat(monday),
                timezone="America/New_York",
                lang="es",
            )
            self.assertTrue(recap["message"].startswith(start), recap["message"])

    def test_english_default(self) -> None:
        """Without ``lang`` the recap stays English."""
        self.log(60, datetime(2026, 12, 8, 15, tzinfo=UTC))
        recap = build_recap(
            self.owner, self.store, now=NOW, timezone="America/New_York"
        )
        self.assertTrue(recap["message"].startswith("This week you studied 1 hour"))
