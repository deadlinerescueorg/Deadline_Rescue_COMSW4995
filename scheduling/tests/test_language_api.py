"""HTTP tests: scheduling text follows ``X-Chat-Language`` (then Accept-Language).

The same request is sent with ``X-Chat-Language: es-MX``, ``en-US`` and no
header. Spanish differs and keeps the facts; ``en-US``, an unknown language
and no header all give exactly the English the app always wrote.
"""

import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx2
from fastapi.testclient import TestClient

from scheduling.api import CSRF_HEADER, CSRF_VALUE, app, planning_time
from scheduling.recap_copy import QUIET_WEEK

ZONE = "America/New_York"
# Wednesday, Nov 25, 2026, 9:00 AM in New York.
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
PREVIEW = {"start_date": "2026-11-25", "timezone": ZONE}
LAB = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
ESSAY = "43c1c4f4-5bd4-44a0-abfa-795e77d78002"
SPANISH = {"X-Chat-Language": "es-MX"}
ENGLISH = {"X-Chat-Language": "en-US"}


def assignment(task_id: str, title: str, due: str, minutes: int) -> dict[str, Any]:
    """Build one intake confirmation entry (``due`` is a local time)."""
    return {
        "id": task_id,
        "title": title,
        "course": "QUIM 101",
        "due": due,
        "minutes": minutes,
        "priority": "normal",
        "source": "tarea.pdf",
        "page": 1,
        "excerpt": "Entrega el informe.",
    }


class LanguageApiTests(unittest.TestCase):
    """One workspace, read in Spanish and in English."""

    def setUp(self) -> None:
        """Isolate the databases and freeze the clock."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(folder.name) / "workspace.sqlite3"),
            DEADLINE_PLAN_DB=str(Path(folder.name) / "plans.sqlite3"),
        )
        environment.start()
        self.addCleanup(environment.stop)
        clock = patch.dict(app.dependency_overrides, {planning_time: lambda: NOW})
        clock.start()
        self.addCleanup(clock.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def confirm(self, *tasks: dict[str, Any]) -> None:
        """Save assignments through intake."""
        self.client.post(
            "/api/intake/confirm", json={"timezone": ZONE, "tasks": list(tasks)}
        ).raise_for_status()

    def three(
        self,
        method: str,
        url: str,
        *,
        json: object = None,
        params: dict[str, str] | None = None,
    ) -> tuple[httpx2.Response, httpx2.Response, httpx2.Response]:
        """Send one request in Spanish, ``en-US`` and with no language header."""
        return (
            self.client.request(method, url, headers=SPANISH, json=json, params=params),
            self.client.request(method, url, headers=ENGLISH, json=json, params=params),
            self.client.request(method, url, json=json, params=params),
        )

    def test_preview_explanation_follows_the_header(self) -> None:
        """Rest rules: the plan says what it keeps in the reader's language."""
        self.client.put(
            "/api/scheduling/constraints/rest", json={"days_off": ["sunday"]}
        ).raise_for_status()
        self.confirm(assignment(LAB, "Informe", "2026-11-27T17:00:00", 120))
        spanish, english, plain = (
            response.json()["explanation"]
            for response in self.three("POST", "/api/scheduling/preview", json=PREVIEW)
        )
        self.assertEqual(english, "Your rest is protected: Sundays off.")
        self.assertEqual(plain, english)
        self.assertEqual(spanish, "Tu descanso está protegido: domingos libres.")
        # The browser's language is the fallback when the UI sent no choice.
        fallback = self.client.post(
            "/api/scheduling/preview",
            json=PREVIEW,
            headers={"Accept-Language": "es-MX,es;q=0.9,en;q=0.8"},
        ).json()["explanation"]
        self.assertEqual(fallback, spanish)
        # An explicit choice wins over the browser, and unknown tags are English.
        chosen = self.client.post(
            "/api/scheduling/preview",
            json=PREVIEW,
            headers={"X-Chat-Language": "en", "Accept-Language": "es"},
        ).json()["explanation"]
        self.assertEqual(chosen, english)
        french = self.client.post(
            "/api/scheduling/preview", json=PREVIEW, headers={"X-Chat-Language": "fr"}
        ).json()["explanation"]
        self.assertEqual(french, english)

    def test_triage_history_and_infeasible_follow_the_header(self) -> None:
        """Infeasible, triage and the plan history read in Spanish."""
        self.confirm(
            assignment(LAB, "Informe", "2026-11-25T10:30:00", 90),
            assignment(ESSAY, "Ensayo", "2026-11-25T10:30:00", 90),
        )
        spanish, english, plain = self.three(
            "POST", "/api/scheduling/preview", json=PREVIEW
        )
        self.assertEqual(english.json()["result"]["status"], "infeasible")
        self.assertTrue(english.json()["explanation"].startswith("Work due by Wed"))
        self.assertEqual(plain.json()["explanation"], english.json()["explanation"])
        self.assertTrue(
            spanish.json()["explanation"].startswith(
                "El trabajo que vence el mié 25 nov"
            )
        )
        triage = {**PREVIEW, "triage": True}
        spanish, english, _ = self.three("POST", "/api/scheduling/preview", json=triage)
        self.assertIn("Here's why", english.json()["explanation"])
        self.assertIn("Te cuento por qué", spanish.json()["explanation"])
        self.assertIn(
            "Te cuento por qué", spanish.json()["history_entry"]["explanation"]
        )
        history = self.client.get("/api/intake/workspace", headers=SPANISH).json()
        self.assertIn("Te cuento por qué", history["plans"][0]["explanation"])

    def test_what_if_summary_follows_the_header(self) -> None:
        """The what-if summary and explanation are written per request."""
        self.confirm(assignment(LAB, "Informe", "2026-11-27T17:00:00", 120))
        body = {**PREVIEW, "limits": {"daily_max_minutes": 60}}
        spanish, english, plain = (
            response.json()
            for response in self.three("POST", "/api/scheduling/what-if", json=body)
        )
        self.assertTrue(english["summary"].startswith("You don't have an approved"))
        self.assertEqual(plain["summary"], english["summary"])
        self.assertTrue(
            spanish["summary"].startswith("Todavía no tienes un plan aprobado")
        )

    def test_recap_and_pace_follow_the_header(self) -> None:
        """A quiet week and a pace not yet learned, in both languages."""
        spanish, english, plain = (
            response.json()["message"]
            for response in self.three("GET", "/api/scheduling/recap")
        )
        self.assertEqual(english, QUIET_WEEK)
        self.assertEqual(plain, english)
        self.assertEqual(
            spanish, "Una semana tranquila. Cuando quieras, tu plan está aquí."
        )
        spanish, english, plain = (
            response.json()["message"]
            for response in self.three("GET", "/api/scheduling/pace")
        )
        self.assertTrue(english.startswith("Once you have finished a few"))
        self.assertEqual(plain, english)
        self.assertNotEqual(spanish, english)

    def test_error_details_follow_the_header(self) -> None:
        """Catalog errors: Spanish detail, the same numbers, English unchanged."""
        cases: list[tuple[str, str, dict[str, Any], int, str, str]] = [
            (
                "PUT",
                "/api/scheduling/reminders",
                {"json": {"minutes": 7}},
                422,
                "Choose Off or one of [5, 10, 15, 30] minutes.",
                "Elige Desactivado o una de estas opciones: [5, 10, 15, 30] minutos.",
            ),
            (
                "POST",
                "/api/scheduling/versions/missing/approve",
                {},
                404,
                "The requested plan version is unavailable. Only the newest 50 "
                "unapproved drafts are kept; generate a new draft.",
                "Esa versión del plan ya no está disponible. Solo se guardan los 50 "
                "borradores sin aprobar más recientes; genera uno nuevo.",
            ),
            (
                "POST",
                "/api/scheduling/feed",
                {},
                403,
                "This request did not come from the Deadline Rescue page. "
                "Reload the page and try again.",
                "Esta solicitud no vino de la página de Deadline Rescue. Recarga la "
                "página e inténtalo de nuevo.",
            ),
            (
                "GET",
                "/api/scheduling/recap",
                {"params": {"tz": "Mars/Olympus"}},
                422,
                "That time zone is not recognised.",
                "No reconocemos esa zona horaria.",
            ),
            (
                "PUT",
                "/api/scheduling/constraints",
                {"json": {"daily_max_minutes": 60, "revision": 5}},
                409,
                "Your limits changed in another tab. Here are the latest.",
                "Tus límites cambiaron en otra pestaña. Aquí tienes los más recientes.",
            ),
        ]
        for method, url, kwargs, status, english_text, spanish_text in cases:
            with self.subTest(url=url):
                spanish, english, plain = self.three(method, url, **kwargs)
                self.assertEqual(
                    [r.status_code for r in (spanish, english, plain)], [status] * 3
                )
                self.assertEqual(english.json(), {"detail": english_text})
                self.assertEqual(plain.json(), {"detail": english_text})
                self.assertEqual(spanish.json(), {"detail": spanish_text})

    def test_feed_rate_limit_keeps_its_retry_header(self) -> None:
        """A localized 429 keeps the ``Retry-After`` header."""
        headers = {CSRF_HEADER: CSRF_VALUE, **SPANISH}
        responses = [
            self.client.post("/api/scheduling/feed", headers=headers) for _ in range(12)
        ]
        limited = [r for r in responses if r.status_code == 429]
        self.assertTrue(limited)
        self.assertIn("Retry-After", limited[0].headers)
        self.assertTrue(limited[0].json()["detail"].startswith("Creaste varios"))


if __name__ == "__main__":
    unittest.main()
