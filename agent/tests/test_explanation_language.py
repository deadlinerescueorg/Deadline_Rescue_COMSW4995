"""The plan explanation the student sees follows the request's language.

A planning tool's report goes to the model, which answers in the student's
own language, so it stays English. The explanation shown beside the reply
(``TurnResult.explanation``, ``ApplyResult.explanation``) and the draft the UI
displays are written in the language of the request instead (``X-Chat-Language``),
from the same solve: nothing language-specific is stored.
"""

import os
from pathlib import Path
from typing import Any

from agent.memory import AgentStore
from agent.messages import LANGUAGE_HEADER
from agent.tests.test_agent_api import WINDOW, AgentHarness, assignment, call, say

ES = {LANGUAGE_HEADER: "es"}


class ExplanationLanguageTests(AgentHarness):
    """Spanish for the student, English for the model, English unchanged."""

    def chat_in(self, message: str, headers: dict[str, str]) -> dict[str, Any]:
        """Send one chat message with the given headers and return the turn."""
        response = self.client.post(
            "/api/agent/chat", data={"message": message, **WINDOW}, headers=headers
        )
        self.assertEqual(response.status_code, 200, response.text)
        result: dict[str, Any] = response.json()
        return result

    def plan_decision(self) -> str:
        """The latest planning decision remembered for later turns."""
        store = AgentStore(Path(os.environ["DEADLINE_AGENT_DB"]))
        decisions = store.recent_decisions(self.owner(), 20)
        return next(d.text for d in decisions if d.kind == "plan")

    def triage_line(self, headers: dict[str, str]) -> str:
        """The latest draft's triage explanation, as the workspace reads it."""
        plans = self.client.get("/api/intake/workspace", headers=headers).json()
        line: str = plans["plans"][0]["explanation"]
        return line

    def test_spanish_triage_turn_explains_in_spanish_and_reports_in_english(
        self,
    ) -> None:
        """A Spanish triage turn: Spanish beside the reply, English for the model."""
        self.confirm(assignment(minutes=600))
        model = self.script(call("generate_triage_plan"), say("Listo."))
        result = self.chat_in("Arma el mejor plan posible, por favor", ES)
        self.assertEqual(result["plan"]["result"]["status"], "triage")
        spanish, english = self.triage_line(ES), self.triage_line({})
        self.assertNotEqual(spanish, english)
        self.assertEqual(result["explanation"].splitlines()[0], spanish)
        # The draft the UI shows is in Spanish too.
        self.assertEqual(result["plan"]["history_entry"]["explanation"], spanish)
        self.assertIn(spanish.splitlines()[0], result["plan"]["explanation"])
        (report,) = model.tool_results()
        self.assertIn(english.splitlines()[0], report)
        self.assertNotIn(spanish.splitlines()[0], report)

    def test_spanish_infeasible_turn_explains_in_spanish(self) -> None:
        """The capacity explanation is Spanish for the student only."""
        self.confirm(assignment(minutes=600))
        model = self.script(call("generate_plan"), say("No cabe."))
        result = self.chat_in("Planifica mi semana", ES)
        self.assertEqual(result["plan"]["result"]["status"], "infeasible")
        self.assertIn("necesita 10 horas", result["explanation"])
        self.assertNotIn("needs 10 hours", result["explanation"])
        self.assertEqual(result["plan"]["explanation"], result["explanation"])
        (report,) = model.tool_results()
        self.assertIn("needs 10 hours", report)
        self.assertNotIn("necesita", report)
        self.assertIn("needs 10 hours", self.plan_decision())

    def test_english_turn_shows_the_model_facing_explanation(self) -> None:
        """English requests see exactly the English text the model was given."""
        self.confirm(assignment(minutes=600))
        model = self.script(call("generate_plan"), say("It cannot fit."))
        result = self.chat_in("Plan my week", {LANGUAGE_HEADER: "en"})
        self.assertIn("needs 10 hours", result["explanation"])
        self.assertEqual(result["plan"]["explanation"], result["explanation"])
        (report,) = model.tool_results()
        self.assertIn(result["explanation"], report)

    def test_applied_proposal_explains_the_replan_in_spanish(self) -> None:
        """Applying a change with the Spanish header returns a Spanish explanation."""
        self.confirm()
        self.script(call("generate_plan"), say("Listo."))
        self.chat_in("Planifica mi semana", ES)
        blocked = {"start": "2026-11-25T14:00:00Z", "end": "2026-11-25T15:00:00Z"}
        self.script(
            call(
                "propose_constraints",
                {"add_blocked": [blocked | {"label": "Club"}]},
            ),
            say("Aplica el cambio para bloquear ese horario."),
        )
        (proposal,) = self.chat_in("Perdí esta mañana por una reunión", ES)["proposals"]
        applied = self.client.post(
            f"/api/agent/proposals/{proposal['id']}/apply", json=WINDOW, headers=ES
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        body = applied.json()
        self.assertIn("choca con un horario ocupado o bloqueado", body["explanation"])
        self.assertNotIn("overlaps busy or blocked time", body["explanation"])
        self.assertEqual(body["plan"]["explanation"], body["explanation"])
        self.assertIn("overlaps busy or blocked time", self.plan_decision())

    def test_applied_proposal_in_english_is_unchanged(self) -> None:
        """Without a Spanish header the apply response stays English."""
        self.confirm()
        self.script(call("generate_plan"), say("Done."))
        self.chat_in("Plan my week", {})
        blocked = {"start": "2026-11-25T14:00:00Z", "end": "2026-11-25T15:00:00Z"}
        self.script(
            call("propose_constraints", {"add_blocked": [blocked]}),
            say("Apply the change."),
        )
        (proposal,) = self.chat_in("I lost this morning", {})["proposals"]
        applied = self.client.post(
            f"/api/agent/proposals/{proposal['id']}/apply", json=WINDOW
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertIn("overlaps busy or blocked time", applied.json()["explanation"])
