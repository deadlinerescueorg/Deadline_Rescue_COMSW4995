"""The agent API's non-chat HTTP errors speak the language the request asks for.

``X-Chat-Language`` (or, failing that, ``Accept-Language``) picks Spanish or
English. English responses must stay exactly the original text, and Spanish
ones must keep the numbers and carry no leftover English.
"""

import unittest
from string import Formatter
from unittest.mock import patch

from agent.tests.test_agent_api import (
    TASK_ID,
    WINDOW,
    AgentHarness,
    call,
    say,
)
from agent.tests.test_extension import CSRF, ESSAY, HEADERS, QUIZ, ExtensionHarness
from agent.texts_errors import AGENT_ERRORS
from agent.tools import _http_failure
from scheduling.explain import STATUS_TEXT, status_text
from scheduling.language import LocalizedHTTPException
from scheduling.solver import SolveResult, SolveStatus
from scheduling.texts_errors import SCHEDULING_ERRORS

ES = {"X-Chat-Language": "es"}
NOT_IN_WINDOW = "That assignment is not in this planning window."
UNKNOWN = "11111111-2222-4333-8444-555555555555"


def fields_of(template: str) -> set[str]:
    """Return the ``{placeholder}`` names a template uses."""
    return {name for _, name, _, _ in Formatter().parse(template) if name}


class ExtensionErrorTests(ExtensionHarness):
    """The extension-email endpoint's refusals in both languages."""

    def test_task_outside_the_window(self) -> None:
        """404 for an unknown assignment is Spanish on request, English otherwise."""
        es = self.draft(task_id=UNKNOWN, headers={**ES, **self.key_headers()})
        self.assertEqual(es.status_code, 404)
        self.assertEqual(
            es.json()["detail"],
            "Esa tarea no está dentro de las dos semanas de este plan.",
        )
        for extra in ({"X-Chat-Language": "en-US"}, {}):
            en = self.draft(task_id=UNKNOWN, headers={**extra, **self.key_headers()})
            self.assertEqual(en.status_code, 404)
            self.assertEqual(en.json()["detail"], NOT_IN_WINDOW)

    def test_assignment_that_fits(self) -> None:
        """409 for an assignment with nothing to ask for."""
        es = self.draft(task_id=ESSAY, headers={**ES, **self.key_headers()})
        en = self.draft(task_id=ESSAY, headers=self.key_headers())
        self.assertEqual(es.status_code, 409, es.text)
        self.assertEqual(
            es.json()["detail"],
            "Esa tarea cabe en tu plan, así que no hace falta pedir nada.",
        )
        self.assertEqual(
            en.json()["detail"],
            "That assignment fits in your plan, so there is nothing to ask for.",
        )

    def test_accept_language_alone_and_override(self) -> None:
        """Accept-Language works alone; X-Chat-Language wins over it."""
        keys = self.key_headers()
        alone = self.draft(
            task_id=UNKNOWN, headers={**keys, "Accept-Language": "es-MX,es;q=0.9"}
        )
        self.assertEqual(
            alone.json()["detail"],
            "Esa tarea no está dentro de las dos semanas de este plan.",
        )
        override = self.draft(
            task_id=UNKNOWN,
            headers={**keys, "Accept-Language": "es", "X-Chat-Language": "en"},
        )
        self.assertEqual(override.json()["detail"], NOT_IN_WINDOW)

    def test_cross_site_write(self) -> None:
        """The same-site refusal is localized."""
        es = self.client.post(
            "/api/agent/extension-draft",
            json={"task_id": QUIZ, **WINDOW},
            headers={**ES, "Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(es.status_code, 403)
        self.assertIn("Recarga la página", es.json()["detail"])
        en = self.client.post(
            "/api/agent/extension-draft",
            json={"task_id": QUIZ, **WINDOW},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(
            en.json()["detail"],
            "This request did not come from the Deadline Rescue page on the same "
            "site. Reload the page and try again.",
        )

    def key_headers(self) -> dict[str, str]:
        """The BYOK and same-origin headers every draft request needs."""
        return {**CSRF, **HEADERS}


class AttachmentAndProposalErrorTests(AgentHarness):
    """Chat attachment and proposal-apply errors in both languages."""

    def test_wrong_attachment_type(self) -> None:
        """A .txt attachment is refused in the request's language."""
        self.confirm()
        for headers, expected in (
            (ES, "Adjunta un archivo .pdf o .ics."),
            ({"X-Chat-Language": "en-US"}, "Attach a .pdf or .ics file."),
            ({}, "Attach a .pdf or .ics file."),
        ):
            response = self.client.post(
                "/api/agent/chat",
                data={"message": "hi", **WINDOW},
                files={"file": ("notes.txt", b"hello")},
                headers=headers,
            )
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["detail"], expected)

    def test_failed_apply_wraps_a_spanish_detail(self) -> None:
        """The Spanish wrapper holds a Spanish reason, not the English one."""
        self.confirm()
        self.script(
            call("propose_progress", {"task_id": TASK_ID, "minutes": 90}),
            call("propose_task_update", {"task_id": TASK_ID, "total_minutes": 60}, "d"),
            say("Two options."),
        )
        first, second = self.chat("progress")["proposals"]
        self.client.post(
            f"/api/agent/proposals/{first['id']}/apply", json=WINDOW
        ).raise_for_status()
        stale = self.client.post(
            f"/api/agent/proposals/{second['id']}/apply", json=WINDOW, headers=ES
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        detail = stale.json()["detail"]
        self.assertTrue(detail.startswith("No se pudo aplicar este cambio: "), detail)
        self.assertNotIn("Estimate", detail)
        self.assertIn("estimación", detail)

    def pending_limits(self) -> list[str]:
        """Create two pending proposals (limit, estimate) and return their IDs."""
        self.confirm()
        self.script(
            call("propose_constraints", {"daily_max_minutes": 120}),
            call("propose_task_update", {"task_id": TASK_ID, "total_minutes": 60}, "d"),
            say("Ok."),
        )
        return [str(p["id"]) for p in self.chat("Limit me")["proposals"]]

    def test_plan_error_after_apply_speaks_the_request_language(self) -> None:
        """A failed replan after applying reads in Spanish; English is unchanged."""
        failed = SolveResult(SolveStatus.SOLVER_ERROR, "MODEL_INVALID")
        spanish = status_text(SolveStatus.SOLVER_ERROR, lang="es")
        ids = self.pending_limits()
        for proposal_id, headers, expected in (
            (ids[0], ES, spanish),
            (ids[1], {}, STATUS_TEXT[SolveStatus.SOLVER_ERROR]),
        ):
            with self.subTest(headers=headers):
                with patch("scheduling.api.solve_schedule", return_value=failed):
                    response = self.client.post(
                        f"/api/agent/proposals/{proposal_id}/apply",
                        json=WINDOW,
                        headers=headers,
                    )
                self.assertEqual(response.json()["plan_error"], expected)

    def test_a_catalog_rejection_is_worded_for_the_student_in_their_language(
        self,
    ) -> None:
        """The model reads English; the apply response reads the turn's language."""
        rejection = LocalizedHTTPException(
            409, SCHEDULING_ERRORS, "reimport", sources="clases.ics"
        )
        spanish = _http_failure(rejection, "es")
        self.assertEqual(
            spanish.student,
            SCHEDULING_ERRORS.text("es", "reimport", sources="clases.ics"),
        )
        self.assertIn("clases.ics", str(spanish.student))
        self.assertIn("Reimport these calendars", spanish.detail)
        english = _http_failure(rejection)
        self.assertEqual(english.student, rejection.detail)

    def test_unexpected_replan_failure_is_spanish_on_request(self) -> None:
        """The catch-all replanning message follows the request language."""
        ids = self.pending_limits()
        for proposal_id, headers, expected in (
            (ids[0], ES, "No pudimos actualizar el plan."),
            (ids[1], {}, "Replanning failed unexpectedly. Try Replan schedule."),
        ):
            with self.subTest(headers=headers):
                with patch("agent.api.refresh_plan", side_effect=RuntimeError("x")):
                    response = self.client.post(
                        f"/api/agent/proposals/{proposal_id}/apply",
                        json=WINDOW,
                        headers=headers,
                    )
                self.assertTrue(response.json()["plan_error"].startswith(expected))


class CatalogTests(unittest.TestCase):
    """Both languages of every key agree."""

    def test_catalog_languages_share_placeholders(self) -> None:
        """Every key exists in both languages with the same fields."""
        self.assertEqual(set(AGENT_ERRORS.en), set(AGENT_ERRORS.es))
        for key, english in AGENT_ERRORS.en.items():
            self.assertEqual(fields_of(english), fields_of(AGENT_ERRORS.es[key]), key)

    def test_key_check_limits_keep_the_wait(self) -> None:
        """The 429 texts carry the number of seconds in both languages."""
        for key in ("key_check_busy", "key_check_fast"):
            self.assertIn("12", AGENT_ERRORS.text("es", key, wait=12))
            self.assertIn("12", AGENT_ERRORS.text("en", key, wait=12))


if __name__ == "__main__":
    unittest.main()
