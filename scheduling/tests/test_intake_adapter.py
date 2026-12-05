"""Exercise the scheduling adapter with the existing workspace contract."""

import os
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast
from unittest.mock import patch

from fastapi.testclient import TestClient

from intake.api import COOKIE_NAME, PlanningInputs, SavedTask, app, planning_inputs
from scheduling.api import _input_revision
from scheduling.intake_adapter import request_from_intake
from scheduling.models import BusyInterval, Session, TaskKind
from scheduling.solver import SolveStatus, solve_schedule
from scheduling.validation import validate_schedule

ZONE = "America/New_York"
START_DATE = date(2026, 11, 25)
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
ASSIGNMENT_ID = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
CALENDAR = (
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Scheduling Test//EN\r\n"
    b"BEGIN:VEVENT\r\nUID:class\r\nDTSTAMP:20261125T140000Z\r\n"
    b"DTSTART:20261125T143000Z\r\nDTEND:20261125T150000Z\r\n"
    b"SUMMARY:Class\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
)


def saved_task(task_id: str, due: str, minutes: int = 30) -> SavedTask:
    """Build a task with the fields currently persisted by intake."""
    return {
        "id": task_id,
        "title": "Lab",
        "course": "COMS 4995",
        "due": due,
        "timezone": ZONE,
        "minutes": minutes,
        "estimated_minutes": minutes,
        "completed_minutes": 0,
        "revision": 1,
        "priority": "normal",
        "kind": "assignment",
        "source": "instructions.pdf",
        "page": 1,
        "excerpt": "source passage",
        "document": None,
        "prerequisites": [],
        "parent": None,
        "stage": None,
    }


class IntakeAdapterTests(unittest.TestCase):
    """Check local deadline boundaries and real intake workspaces."""

    def test_filters_deadlines_using_local_midnights_across_dst(self) -> None:
        """The fourteenth day can end later in UTC after the clock changes.

        Only work due before the window is excluded; work due as it ends must
        fit in it, and work due after it gets a head start.
        """
        start = date(2026, 10, 31)
        now = datetime(2026, 10, 31, 4, tzinfo=UTC)
        inputs: PlanningInputs = {
            "tasks": [
                saved_task("before", "2026-10-31T03:59:59+00:00"),
                saved_task("at-start", "2026-10-31T04:00:00+00:00"),
                saved_task("last-day", "2026-11-14T04:59:59+00:00", minutes=31),
                saved_task("at-end", "2026-11-14T05:00:00+00:00"),
            ],
            "busy": [],
            "plans": [],
            "calendars": [],
        }
        adapted = request_from_intake(inputs, start_date=start, timezone=ZONE, now=now)
        self.assertEqual(adapted.excluded_task_ids, ("before",))
        self.assertEqual(
            [task.id for task in adapted.request.tasks],
            ["at-start", "last-day", "at-end"],
        )
        # Work due exactly as the window ends must fit in it, as before.
        self.assertEqual(adapted.request.head_start_targets(), {})
        last_task = adapted.request.tasks[1]
        self.assertEqual(last_task.remaining_minutes, 31)
        self.assertEqual(last_task.required_blocks, 2)
        self.assertEqual(len(inputs["tasks"]), 4)

    def test_exam_kind_reaches_the_request_and_the_fingerprint(self) -> None:
        """An exam is planned as one and changes the planning fingerprint."""
        plain = saved_task("midterm", "2026-12-01T14:00:00+00:00")
        exam: SavedTask = {**plain, "kind": "exam"}

        def inputs(task: SavedTask) -> PlanningInputs:
            return {"tasks": [task], "busy": [], "plans": [], "calendars": []}

        adapted = request_from_intake(
            inputs(exam), start_date=date(2026, 11, 25), timezone=ZONE, now=NOW
        )
        self.assertEqual(adapted.request.tasks[0].kind, TaskKind.EXAM)
        self.assertNotEqual(
            _input_revision(inputs(plain)), _input_revision(inputs(exam))
        )
        # Workspaces without exams keep the fingerprint they had before kinds.
        legacy = {key: value for key, value in plain.items() if key != "kind"}
        old = cast("PlanningInputs", {**inputs(plain), "tasks": [legacy]})
        self.assertEqual(_input_revision(inputs(plain)), _input_revision(old))

    def test_overdue_task_inside_the_window_remains_in_the_request(self) -> None:
        """Keep work that is already overdue on an in-scope date."""
        inputs: PlanningInputs = {
            "tasks": [saved_task("overdue", "2026-11-25T13:30:00Z")],
            "busy": [],
            "plans": [],
            "calendars": [],
        }
        adapted = request_from_intake(
            inputs, start_date=START_DATE, timezone=ZONE, now=NOW
        )
        self.assertEqual(adapted.excluded_task_ids, ())
        self.assertEqual(solve_schedule(adapted.request).status, SolveStatus.INFEASIBLE)

    def test_empty_workspace_yields_an_empty_plan(self) -> None:
        """A workspace can have no confirmed tasks or imported calendar."""
        adapted = request_from_intake(
            {"tasks": [], "busy": [], "plans": [], "calendars": []},
            start_date=START_DATE,
            timezone=ZONE,
            now=NOW,
        )
        self.assertEqual(adapted.excluded_task_ids, ())
        result = solve_schedule(adapted.request)
        self.assertEqual(result.status, SolveStatus.FEASIBLE)
        self.assertEqual(result.sessions, ())

    def test_rejects_an_unqualified_stored_deadline(self) -> None:
        """A corrupt deadline must keep the time-zone validation at the boundary."""
        inputs: PlanningInputs = {
            "tasks": [saved_task("corrupt", "2026-11-25T16:00:00")],
            "busy": [],
            "plans": [],
            "calendars": [],
        }
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            request_from_intake(inputs, start_date=START_DATE, timezone=ZONE, now=NOW)

    def test_schedules_a_task_and_calendar_saved_by_intake(self) -> None:
        """Pass actual SQLite-backed intake output through the pure adapter."""
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, DEADLINE_DB=str(Path(folder) / "intake.sqlite3")),
            TestClient(app) as client,
        ):
            # A new task is confirmed without a revision, unlike a saved one.
            reviewed = {
                k: v
                for k, v in saved_task(
                    ASSIGNMENT_ID, "2026-11-25T11:00:00", minutes=90
                ).items()
                if k != "revision"
            }
            client.post(
                "/api/intake/confirm", json={"timezone": ZONE, "tasks": [reviewed]}
            ).raise_for_status()
            client.post(
                "/api/intake/calendar",
                files={"file": ("classes.ics", CALENDAR, "text/calendar")},
                data={"timezone": ZONE, "start": START_DATE.isoformat()},
            ).raise_for_status()
            inputs = planning_inputs(client.cookies[COOKIE_NAME])

        adapted = request_from_intake(
            inputs, start_date=START_DATE, timezone=ZONE, now=NOW
        )
        self.assertEqual(adapted.excluded_task_ids, ())
        self.assertEqual(
            adapted.request.busy,
            (BusyInterval(NOW.replace(minute=30), NOW.replace(hour=15)),),
        )
        result = solve_schedule(adapted.request)
        self.assertEqual(result.status, SolveStatus.FEASIBLE)
        self.assertEqual(
            result.sessions,
            (
                Session(ASSIGNMENT_ID, NOW, NOW.replace(minute=30)),
                Session(
                    ASSIGNMENT_ID, NOW.replace(hour=15), NOW.replace(hour=15, minute=30)
                ),
                Session(
                    ASSIGNMENT_ID, NOW.replace(hour=15, minute=30), NOW.replace(hour=16)
                ),
            ),
        )
        self.assertEqual(validate_schedule(adapted.request, result.sessions), ())
