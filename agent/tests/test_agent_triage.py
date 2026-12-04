"""The assistant can make the best plan anyway when the work cannot all fit."""

import json
import os
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from agent.loop import PLANNING_TOOLS
from agent.memory import AgentStore
from agent.tools import (
    TOOLS,
    NoArgs,
    ToolContext,
    VersionArgs,
    export_calendar,
    generate_plan,
    generate_triage_plan,
    validate_plan,
)
from intake.api import Confirmation, Task, confirm
from scheduling.plan_store import PlanStore

ZONE = "America/New_York"
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
OWNER = "alice"


def saved_task(title: str, priority: str) -> Task:
    """Build a 90-minute task due 10:30 local time, when only 90 minutes are free."""
    return Task.model_validate(
        {
            "id": str(uuid4()),
            "title": title,
            "course": "CHEM 101",
            "due": "2026-11-25T10:30:00",
            "minutes": 90,
            "priority": priority,
            "source": "lab.pdf",
            "page": 1,
            "excerpt": "Submit it.",
        }
    )


class TriageToolTests(unittest.TestCase):
    """Call the triage tool directly against isolated stores."""

    def setUp(self) -> None:
        """Confirm two assignments that cannot both fit."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict(
            os.environ, DEADLINE_DB=str(Path(folder.name) / "intake.sqlite3")
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.plans = PlanStore(Path(folder.name) / "plans.sqlite3")
        self.ctx = ToolContext(
            owner=OWNER,
            turn="t",
            now=NOW,
            plans=self.plans,
            memory=AgentStore(Path(folder.name) / "agent.sqlite3"),
            start_date=date(2026, 11, 25),
            timezone=ZONE,
        )
        confirm(
            Confirmation(
                tasks=[saved_task("Essay", "high"), saved_task("Quiz", "low")],
                timezone=ZONE,
            ),
            OWNER,
        )

    def test_triage_tool_saves_a_labelled_draft_that_validates_and_exports(
        self,
    ) -> None:
        """The draft names what is cut, validates as partial, and exports."""
        self.assertIn("status: infeasible", generate_plan(self.ctx, NoArgs()))
        report = generate_triage_plan(self.ctx, NoArgs())
        self.assertIn("status: triage", report)
        self.assertIn("Quiz is skipped", report)
        assert self.ctx.plan is not None
        version = self.ctx.plan.version_id
        assert version is not None
        checked = json.loads(validate_plan(self.ctx, VersionArgs(version_id=version)))
        self.assertTrue(checked["valid"])
        self.assertTrue(checked["leaves_work_unplanned"])
        self.plans.approve(OWNER, version, NOW)
        self.assertIn("3 sessions", export_calendar(self.ctx, NoArgs()))

    def test_triage_counts_as_a_planning_call(self) -> None:
        """The per-turn solver cap covers the triage tool too."""
        self.assertIn("generate_triage_plan", TOOLS)
        self.assertIn("generate_triage_plan", PLANNING_TOOLS)
