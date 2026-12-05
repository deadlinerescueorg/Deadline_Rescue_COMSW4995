"""The pace report in Spanish: calm suggestions, English unchanged."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

from fastapi.testclient import TestClient

from intake.api import COOKIE_NAME
from scheduling import pace_report
from scheduling.api import app
from scheduling.pace_report import PaceReport
from scheduling.plan_store import PlanStore
from scheduling.texts_pace import PACE

ZONE = "America/New_York"
IDS = [str(uuid5(NAMESPACE_URL, f"pace-es-{n}")) for n in range(8)]


def task(task_id: str, minutes: int, course: str = "CHEM 101") -> dict[str, object]:
    """A confirmable task payload."""
    return {
        "id": task_id,
        "title": f"Task {task_id[:4]}",
        "course": course,
        "due": "2026-12-20T23:00:00",
        "minutes": minutes,
        "priority": "normal",
        "source": "a.pdf",
        "page": 1,
        "excerpt": "Do it.",
    }


class SentenceTests(unittest.TestCase):
    """The one-line suggestion."""

    def test_english_sentences_unchanged(self) -> None:
        """The original wording, by default."""
        self.assertEqual(
            pace_report._sentence(20, "CHEM 101", "course"),
            "You've tended to need about 20% more time than estimated"
            " on CHEM 101 work. Plan with that?",
        )
        self.assertEqual(
            pace_report._sentence(-10, "CHEM 101", "all"),
            "You've tended to need about 10% less time than estimated"
            " on your assignments. Plan with that?",
        )

    def test_spanish_sentences(self) -> None:
        """More and less time, for a course and overall."""
        self.assertEqual(
            pace_report._sentence(20, "CHEM 101", "course", "es"),
            "Sueles necesitar alrededor de un 20 % más de tiempo del estimado"
            " en tus tareas de CHEM 101. ¿Planificamos con eso?",
        )
        self.assertEqual(
            pace_report._sentence(-10, "CHEM 101", "all", "es"),
            "Sueles necesitar alrededor de un 10 % menos de tiempo del estimado"
            " en tus tareas. ¿Planificamos con eso?",
        )

    def test_catalog_parity(self) -> None:
        """Both languages define the same keys."""
        self.assertEqual(set(PACE.en), set(PACE.es))


class SpanishReportTests(unittest.TestCase):
    """``build_report`` with ``lang``."""

    def setUp(self) -> None:
        """Fresh databases and a client."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(folder.name) / "w.sqlite3"),
            DEADLINE_PLAN_DB=str(Path(folder.name) / "p.sqlite3"),
        )
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def confirm(self, *tasks: dict[str, object]) -> None:
        """Save tasks through intake."""
        self.client.post(
            "/api/intake/confirm", json={"timezone": ZONE, "tasks": list(tasks)}
        ).raise_for_status()

    def finish(self, task_id: str, first: int, final: int) -> None:
        """See a task at ``first`` minutes, raise it to ``final``, log it all."""
        self.confirm(task(task_id, first))
        self.client.get("/api/intake/workspace")
        self.confirm(task(task_id, final))
        self.client.post(
            f"/api/intake/tasks/{task_id}/work",
            json={
                "entry_id": str(uuid5(NAMESPACE_URL, f"work-{task_id}")),
                "minutes": final,
            },
        ).raise_for_status()
        self.client.get("/api/intake/workspace")

    def report(self, lang: str | None = None) -> PaceReport:
        """Build the report for the client's workspace."""
        owner = self.client.cookies[COOKIE_NAME]
        store = PlanStore(Path(os.environ["DEADLINE_PLAN_DB"]))
        if lang == "es":
            return pace_report.build_report(owner, store, lang="es")
        return pace_report.build_report(owner, store)

    def test_not_ready_message(self) -> None:
        """A new workspace gets a warm Spanish promise."""
        self.client.get("/api/intake/workspace")
        spanish = self.report("es")
        english = self.report()
        self.assertEqual(
            english["message"],
            "Once you have finished a few assignments, Deadline Rescue can "
            "offer to fit your plan to how you really work.",
        )
        self.assertNotEqual(spanish["message"], english["message"])
        self.assertIn("Deadline Rescue", spanish["message"])
        self.assertNotIn("assignments", spanish["message"])

    def test_suggestions_in_spanish(self) -> None:
        """Message and suggestion text are Spanish; the numbers match English."""
        for n in range(3):
            self.finish(IDS[n], 60, 90)
        self.confirm(task(IDS[5], 100))
        spanish = self.report("es")
        english = self.report()
        self.assertEqual(
            spanish["message"],
            "Según lo que ya terminaste, algunas estimaciones podrían tener más"
            " margen.",
        )
        (es_item,) = spanish["suggestions"]
        (en_item,) = english["suggestions"]
        self.assertEqual(es_item["to_minutes"], en_item["to_minutes"])
        self.assertEqual(es_item["percent"], en_item["percent"])
        self.assertIn("más de tiempo", es_item["message"])
        self.assertNotIn("more time", es_item["message"])
        self.assertIn("more time", en_item["message"])

    def test_all_lined_up_message(self) -> None:
        """Estimates that already match give the reassuring line."""
        for n in range(3):
            self.finish(IDS[n], 60, 60)
        spanish = self.report("es")
        self.assertEqual(spanish["suggestions"], [])
        self.assertEqual(
            spanish["message"],
            "Tus estimaciones van muy bien con tu forma de trabajar.",
        )
        self.assertEqual(
            self.report()["message"],
            "Your estimates are lining up well with how you work.",
        )
