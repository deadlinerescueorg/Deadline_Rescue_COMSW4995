"""Unit tests for tool edge cases, explanations and proposal application."""

import os
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from agent.explain import (
    capacity_shortfalls,
    explain_changes,
    explain_infeasible,
)
from agent.memory import AgentStore, Proposal
from agent.proposals import apply_proposal
from agent.tools import (
    TOOLS,
    Attachment,
    BlockArgs,
    ConstraintArgs,
    NoArgs,
    ParseArgs,
    TaskUpdateArgs,
    ToolContext,
    ToolError,
    VersionArgs,
    clock_line,
    export_calendar,
    generate_plan,
    get_pace_summary,
    get_workspace,
    parse_attachment,
    parse_instructions,
    propose_constraints,
    propose_task_update,
    refresh_plan,
    replan,
    run_tool,
    tool_schemas,
    validate_plan,
    when,
)
from intake.api import (
    Confirmation,
    Task,
    WorkEntry,
    confirm,
    planning_inputs,
    record_work,
)
from scheduling.constraints import StudentConstraints
from scheduling.models import BusyInterval, ScheduleRequest, Session
from scheduling.models import Task as PlanTask
from scheduling.plan_store import PaceTask, PlanStore
from scheduling.replan import MovedSession, PlanDiff

ZONE = "America/New_York"
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
TASK_ID = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
OWNER = "alice"


def saved_task(**changes: object) -> Task:
    """Build an intake task due the next day."""
    data: dict[str, object] = {
        "id": TASK_ID,
        "title": "Lab report",
        "course": "CHEM 101",
        "due": "2026-11-26T13:00:00",
        "minutes": 90,
        "priority": "normal",
        "source": "lab.pdf",
        "page": 1,
        "excerpt": "Submit it.",
    }
    return Task.model_validate(data | changes)


class ToolContextTests(unittest.TestCase):
    """Call tools directly against isolated stores."""

    def setUp(self) -> None:
        """Create databases and a context for one owner."""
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

    def confirm(self, *tasks: Task) -> None:
        """Save tasks for the owner."""
        confirm(Confirmation(tasks=list(tasks or [saved_task()]), timezone=ZONE), OWNER)

    def test_pace_summary_is_read_only_and_calm(self) -> None:
        """The pace tool reports a suggestion but changes and proposes nothing."""
        self.confirm(saved_task())
        for n in range(3):
            self.plans.sync_pace(OWNER, [PaceTask(f"done{n}", "CHEM 101", 60, 60)])
            self.plans.sync_pace(OWNER, [PaceTask(f"done{n}", "CHEM 101", 90, 90)])
        before = planning_inputs(OWNER)["tasks"]
        text = get_pace_summary(self.ctx, NoArgs())
        self.assertIn("more time", text)
        self.assertIn("pace summary", text)
        self.assertEqual(planning_inputs(OWNER)["tasks"], before)
        self.assertEqual(self.ctx.proposals, [])

    def test_pace_summary_with_no_history(self) -> None:
        """With nothing finished the tool says so rather than guessing."""
        self.confirm(saved_task())
        text = get_pace_summary(self.ctx, NoArgs())
        self.assertIn('"ready": false', text)

    def test_pasted_zoned_deadline_is_filled_in_workspace_zone(self) -> None:
        """A pasted deadline stated in ET converts to the workspace zone."""
        text = "Lab 4 due Dec 4, 2026 at 5:00 PM ET"
        parse_instructions(self.ctx, ParseArgs(text=text))
        self.assertEqual(len(self.ctx.candidates), 1)
        self.assertEqual(self.ctx.candidates[0]["due"], "2026-12-04T17:00")
        self.assertFalse(self.ctx.candidates[0]["needs_date_review"])

    def test_attached_pdf_zoned_deadline_is_filled(self) -> None:
        """An uploaded PDF's zoned deadline also converts to the workspace zone."""
        self.ctx.attachment = Attachment("syllabus.pdf", b"%PDF")
        with patch(
            "agent.tools.pdf_pages",
            return_value=["Lab 4 due Dec 4, 2026 at 5:00 PM ET"],
        ):
            parse_attachment(self.ctx, NoArgs())
        self.assertEqual(self.ctx.candidates[0]["due"], "2026-12-04T17:00")

    def test_schemas_inline_nested_models(self) -> None:
        """Tool schemas carry no $ref so every provider can read them."""
        for tool in TOOLS.values():
            schema = tool.schema()
            self.assertNotIn("$ref", str(schema))
            self.assertNotIn("$defs", str(schema))
            self.assertEqual(schema["function"]["parameters"]["type"], "object")
        self.assertEqual(len(tool_schemas()), len(TOOLS))
        offered = {t["function"]["name"] for t in tool_schemas(self.ctx)}
        self.assertEqual(
            set(TOOLS) - offered, {"parse_attachment", "import_calendar_attachment"}
        )
        blocked = TOOLS["propose_constraints"].schema()["function"]["parameters"]
        item = blocked["properties"]["add_blocked"]["items"]
        self.assertEqual(set(item["required"]), {"start", "end"})

    def test_no_baseline_and_missing_versions(self) -> None:
        """Replan and validate explain what is missing instead of guessing."""
        with self.assertRaises(ToolError):
            replan(self.ctx, VersionArgs())
        with self.assertRaises(ToolError):
            validate_plan(self.ctx, VersionArgs())
        with self.assertRaises(ToolError):
            validate_plan(self.ctx, VersionArgs(version_id="missing"))
        outcome = run_tool(self.ctx, "replan", '{"version_id": "missing"}')
        self.assertFalse(outcome.ok)
        self.assertFalse(outcome.retryable)
        self.assertIn("unavailable", outcome.content)

    def test_refresh_plan_drafts_then_replans_from_latest(self) -> None:
        """Applying a proposal drafts the first plan and revises later ones."""
        self.confirm()
        self.assertIn("status: feasible", refresh_plan(self.ctx))
        first = self.ctx.plan
        assert first is not None
        assert first.version_id
        report = refresh_plan(self.ctx)
        # Baselines are named by label, never by raw ID: the latest draft
        # first, then the approved plan once there is one.
        self.assertTrue(report.startswith("Replanned from the draft from "), report)
        self.assertNotIn(f"from version {first.version_id}", report)
        self.plans.approve(OWNER, first.version_id, NOW)
        again = refresh_plan(self.ctx)
        self.assertTrue(again.startswith("Replanned from the plan from "), again)
        self.assertIn(", approved.", again.splitlines()[0])

    def test_window_conflicts_and_excluded_tasks(self) -> None:
        """Route rejections are tool errors; out-of-window work is named."""
        # Work due before the window is out of it; work due after gets a head start.
        outside = saved_task(id=str(uuid4()), title="Final", due="2026-11-20T09:00:00")
        self.confirm(saved_task(), outside)
        report = generate_plan(self.ctx, NoArgs())
        self.assertIn('"outside_window": ["Final"]', report)
        bad = replace(self.ctx, timezone="Mars/Base")
        with self.assertRaises(ToolError):
            generate_plan(bad, NoArgs())
        with (
            patch(
                "agent.tools.replan_version",
                side_effect=HTTPException(409, "Inputs conflict."),
            ),
            self.assertRaises(ToolError) as caught,
        ):
            replan(self.ctx, VersionArgs(version_id="x"))
        self.assertFalse(caught.exception.retryable)

    def test_export_rejects_invalid_or_empty_approvals(self) -> None:
        """Export never links to an empty or invalid approved snapshot."""
        self.confirm()
        generate_plan(self.ctx, NoArgs())
        assert self.ctx.plan is not None
        assert self.ctx.plan.version_id
        self.plans.approve(OWNER, self.ctx.plan.version_id, NOW)
        with patch("agent.tools.validate_schedule", return_value=("bad",)):
            with self.assertRaises(ToolError) as caught:
                export_calendar(self.ctx, NoArgs())
            self.assertIn("failed validation", caught.exception.detail)
        stored = self.plans.get(OWNER, self.ctx.plan.version_id)
        assert stored is not None
        empty = replace(stored, sessions=())
        with (
            patch.object(self.plans, "latest_approved", return_value=empty),
            patch("agent.tools.validate_schedule", return_value=()),
            self.assertRaises(ToolError) as caught,
        ):
            export_calendar(self.ctx, NoArgs())
        self.assertIn("no study sessions", caught.exception.detail)

    def test_task_update_checks(self) -> None:
        """Updates need a field, respect logged work and convert offsets."""
        self.confirm()
        task_id = saved_task().id
        with self.assertRaises(ToolError):
            propose_task_update(self.ctx, TaskUpdateArgs(task_id=task_id))
        record_work(task_id, WorkEntry(entry_id=uuid4(), minutes=60), OWNER)
        with self.assertRaises(ToolError):
            propose_task_update(
                self.ctx, TaskUpdateArgs(task_id=task_id, total_minutes=30)
            )
        summary = propose_task_update(
            self.ctx,
            TaskUpdateArgs(
                task_id=task_id, due_date=date(2026, 11, 28), due_time=time(17)
            ),
        )
        self.assertIn("2026-11-28 17:00 EST (UTC-05:00, Sat)", summary)
        self.assertEqual(self.ctx.proposals[0].payload["due_local"], "2026-11-28T17:00")

    def test_times_shown_to_the_model_carry_year_and_offset(self) -> None:
        """Every time label names the year, zone, UTC offset and weekday."""
        self.assertEqual(when(NOW, ZONE), "2026-11-25 09:00 EST (UTC-05:00, Wed)")
        summer = datetime(2026, 7, 1, 16, tzinfo=UTC)
        self.assertEqual(
            when(summer, "Asia/Kolkata"), "2026-07-01 21:30 IST (UTC+05:30, Wed)"
        )
        self.assertEqual(
            clock_line(self.ctx),
            "Today is Wednesday 2026-11-25. The current time is 09:00 in "
            "America/New_York (EST, UTC-05:00).",
        )
        self.confirm()
        snapshot = get_workspace(self.ctx, NoArgs())
        self.assertIn('"now": "2026-11-25 09:00 EST (UTC-05:00, Wed)"', snapshot)
        self.assertIn('"due": "2026-11-26 13:00 EST (UTC-05:00, Thu)"', snapshot)

    def test_past_deadlines_are_refused_across_a_year_boundary(self) -> None:
        """A date-only-in-spirit "Jan 15" in December must not land in the past."""
        self.confirm()
        december = replace(
            self.ctx,
            now=datetime(2026, 12, 20, 15, tzinfo=UTC),
            start_date=date(2026, 12, 20),
        )
        with self.assertRaises(ToolError) as caught:
            propose_task_update(
                december,
                TaskUpdateArgs.model_validate(
                    {
                        "task_id": TASK_ID,
                        "due_date": "2026-01-15",
                        "due_time": "17:00",
                    }
                ),
            )
        self.assertFalse(caught.exception.retryable)
        self.assertIn("in the past", caught.exception.detail)
        self.assertIn("2026-12-20", caught.exception.detail)
        self.assertEqual(december.proposals, [])
        summary = propose_task_update(
            december,
            TaskUpdateArgs.model_validate(
                {"task_id": TASK_ID, "due_date": "2027-01-15", "due_time": "17:00"}
            ),
        )
        self.assertIn("2027-01-15 17:00 EST (UTC-05:00, Fri)", summary)
        self.assertIn("2027-01-15", december.proposals[0].summary)

    def test_blocked_time_that_already_ended_is_refused(self) -> None:
        """Blocking a period that is over cannot change any plan."""
        past = NOW - timedelta(hours=3)
        with self.assertRaises(ToolError) as caught:
            propose_constraints(
                self.ctx,
                ConstraintArgs(
                    add_blocked=[BlockArgs(start=past, end=past + timedelta(hours=1))]
                ),
            )
        self.assertFalse(caught.exception.retryable)
        self.assertIn("already over", caught.exception.detail)
        summary = propose_constraints(
            self.ctx,
            ConstraintArgs(
                add_blocked=[BlockArgs(start=NOW, end=NOW + timedelta(hours=1))]
            ),
        )
        self.assertIn("2026-11-25 09:00 EST (UTC-05:00, Wed)", summary)

    def test_blocked_times_accept_local_wall_clock_in_the_planning_zone(
        self,
    ) -> None:
        """Local times are placed in the planning zone; offsets still work."""
        outcome = run_tool(
            self.ctx,
            "propose_constraints",
            '{"add_blocked": [{"start": "2026-11-26T18:00", "end": "2026-11-26T21:00",'
            ' "label": "Rehearsal"}, {"start": "2026-11-27T23:00:00Z",'
            ' "end": "2026-11-28T01:00:00Z"}]}',
        )
        self.assertTrue(outcome.ok, outcome.content)
        (proposal,) = self.ctx.proposals
        starts = [b["start"] for b in proposal.payload["add_blocked"]]
        self.assertEqual(starts, ["2026-11-26T18:00:00-05:00", "2026-11-27T23:00:00Z"])
        self.assertIn("2026-11-26 18:00 EST (UTC-05:00, Thu)", proposal.summary)
        self.assertIn("2026-11-27 18:00 EST (UTC-05:00, Fri)", proposal.summary)

    def test_local_blocked_times_in_a_dst_gap_are_refused(self) -> None:
        """A wall-clock time the clocks skip or repeat needs the student."""
        outcome = run_tool(
            self.ctx,
            "propose_constraints",
            '{"add_blocked": [{"start": "2027-03-14T02:30",'
            ' "end": "2027-03-14T04:00"}]}',
        )
        self.assertFalse(outcome.ok)
        self.assertIn("skipped or repeated", outcome.content)
        self.assertTrue(outcome.refusal)

    def test_blocked_time_edge_cases(self) -> None:
        """Reversed periods are retryable errors; clearing is summarized."""
        reversed_block = BlockArgs(start=NOW + timedelta(hours=2), end=NOW)
        with self.assertRaises(ToolError) as caught:
            propose_constraints(self.ctx, ConstraintArgs(add_blocked=[reversed_block]))
        self.assertTrue(caught.exception.retryable)
        self.assertIn("must end after it starts", caught.exception.detail)
        far = NOW + timedelta(days=740)
        with self.assertRaises(ToolError) as caught:
            propose_constraints(
                self.ctx,
                ConstraintArgs(
                    add_blocked=[BlockArgs(start=far, end=far + timedelta(hours=1))]
                ),
            )
        self.assertIn("within two years", caught.exception.detail)
        block = {
            "start": NOW.isoformat(),
            "end": (NOW + timedelta(hours=1)).isoformat(),
        }
        self.plans.save_constraints(
            OWNER, StudentConstraints.model_validate({"blocked": [block]})
        )
        summary = propose_constraints(self.ctx, ConstraintArgs(clear_blocked=True))
        self.assertIn("clear existing blocked time", summary)

    def test_date_only_times_are_rejected_with_a_clear_error(self) -> None:
        """A bare date is not silently read as midnight."""
        self.confirm()
        outcome = run_tool(
            self.ctx,
            "propose_constraints",
            '{"add_blocked": [{"start": "2026-12-04", "end": "2026-12-04T10:00"}]}',
        )
        self.assertFalse(outcome.ok)
        self.assertIn("Give a time as well as the date", outcome.content)
        self.assertEqual(self.ctx.proposals, [])

    def test_deadline_without_a_time_asks_and_never_keeps_the_old_time(self) -> None:
        """A date-only deadline proposes nothing; the server asks for the time."""
        self.confirm()
        outcome = run_tool(
            self.ctx,
            "propose_task_update",
            f'{{"task_id": "{TASK_ID}", "due_date": "2026-11-27"}}',
        )
        self.assertTrue(outcome.ok)
        self.assertEqual(self.ctx.proposals, [])
        self.assertEqual(self.ctx.clarification, "What time on 2026-11-27 is it due?")
        self.assertNotIn("13:00", outcome.content + (self.ctx.clarification or ""))

    def test_deadline_question_is_spanish_for_a_spanish_turn(self) -> None:
        """The server-written question follows the turn's language."""
        self.confirm()
        self.ctx.language = "es"
        run_tool(
            self.ctx,
            "propose_task_update",
            f'{{"task_id": "{TASK_ID}", "due_date": "2026-11-27", "total_minutes": 9}}',
        )
        self.assertEqual(self.ctx.proposals, [])
        self.assertEqual(self.ctx.clarification, "¿A qué hora vence el 2026-11-27?")

    def test_deadline_fields_are_strictly_validated(self) -> None:
        """A time needs a date; the legacy combined field and bad forms are refused."""
        self.confirm()
        for arguments in (
            f'{{"task_id": "{TASK_ID}", "due_time": "17:00"}}',
            f'{{"task_id": "{TASK_ID}", "due_local": "2026-11-27T17:00"}}',
            f'{{"task_id": "{TASK_ID}", "due_date": "2026-11-27", "due_time": 1700}}',
            f'{{"task_id": "{TASK_ID}", "due_date": "2026-11-27T17:00"}}',
        ):
            with self.subTest(arguments=arguments):
                outcome = run_tool(self.ctx, "propose_task_update", arguments)
                self.assertFalse(outcome.ok)
        self.assertEqual(self.ctx.proposals, [])
        self.assertIsNone(self.ctx.clarification)

    def test_apply_rejects_unknown_and_vanished_targets(self) -> None:
        """Unknown proposal kinds and deleted tasks are not applied."""
        for kind, payload in (
            ("rename_course", {}),
            ("update_task", {"task_id": TASK_ID, "total_minutes": 60}),
        ):
            with self.subTest(kind=kind), self.assertRaises(HTTPException):
                apply_proposal(
                    OWNER,
                    Proposal(
                        turn="t", kind=kind, summary="x", payload=payload, created=NOW
                    ),
                    self.plans,
                )

    def test_constraint_apply_merges_with_current_limits(self) -> None:
        """Applying keeps limits not mentioned and can clear them."""
        start = NOW + timedelta(hours=8)
        block = {
            "start": start.isoformat(),
            "end": (start + timedelta(hours=1)).isoformat(),
        }
        for payload, expected in (
            ({"daily_max_minutes": 120}, (120, 0)),
            ({"add_blocked": [block]}, (120, 1)),
            ({"clear_daily_max": True}, (None, 1)),
            ({"clear_blocked": True}, (None, 0)),
        ):
            apply_proposal(
                OWNER,
                Proposal(
                    turn="t",
                    kind="set_constraints",
                    summary="x",
                    payload=payload,
                    created=NOW,
                ),
                self.plans,
            )
            saved = self.plans.constraints(OWNER)
            assert saved is not None
            self.assertEqual((saved.daily_max_minutes, len(saved.blocked)), expected)


class ExplainTests(unittest.TestCase):
    """Explanations follow from the request, not from the model."""

    def request(
        self,
        *,
        busy: tuple[BusyInterval, ...] = (),
        daily_max_minutes: int | None = None,
    ) -> ScheduleRequest:
        """Build a request with one task due late on the first day."""
        return ScheduleRequest(
            start_date=date(2026, 11, 25),
            timezone=ZONE,
            now=NOW,
            tasks=(PlanTask("a", datetime(2026, 11, 26, 4, tzinfo=UTC), 240),),
            busy=busy,
            daily_max_minutes=daily_max_minutes,
        )

    def test_daily_limit_shortfall(self) -> None:
        """A daily cap lowers available capacity in the certificate."""
        (shortfall,) = capacity_shortfalls(self.request(daily_max_minutes=120))
        self.assertEqual(
            (shortfall.required_minutes, shortfall.available_minutes), (240, 120)
        )
        self.assertIn(
            "only 2 hours",
            explain_infeasible(self.request(daily_max_minutes=120), {"a": "Essay"}),
        )
        self.assertEqual(capacity_shortfalls(self.request()), [])

    def test_combined_constraints_fallback(self) -> None:
        """Without a raw capacity gap, the explanation names combined limits."""
        text = explain_infeasible(self.request(), {})
        self.assertIn("cannot all fit together", text)

    def test_change_lines(self) -> None:
        """Moved, added and removed blocks each get a sentence."""
        start = datetime(2026, 11, 25, 15, tzinfo=UTC)
        old = Session("a", start, start + timedelta(minutes=30))
        new = Session(
            "a", start + timedelta(hours=1), start + timedelta(hours=1, minutes=30)
        )
        request = self.request(busy=(BusyInterval(old.start, old.end),))
        lines = explain_changes(
            PlanDiff(moved=(MovedSession(old, new),), added=(new,), removed=(old,)),
            request,
            {"a": "Essay"},
        )
        self.assertIn("overlaps busy or blocked time", lines[0])
        self.assertIn("Essay: added", lines[1])
        self.assertIn("Essay: removed", lines[2])
        quiet = explain_changes(
            PlanDiff(moved=(MovedSession(old, new),)), self.request(), {}
        )
        self.assertIn("other changes needed that time", quiet[0])
