"""Triage plans: the best valid plan when not all of the work can fit."""

import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import product
from pathlib import Path
from typing import cast
from unittest.mock import patch
from uuid import uuid4

from scheduling import solver
from scheduling.explain import explain_triage
from scheduling.export import StoredPlanVersion
from scheduling.models import (
    BLOCK,
    IMPORTANCE_WEIGHTS,
    BusyInterval,
    Importance,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.plan_store import PlanStore
from scheduling.replan import replan_schedule
from scheduling.solver import (
    SolveStatus,
    _Limits,
    _Objective,
    _Search,
    _StopAtBound,
    solve_schedule,
)
from scheduling.solver import _search as real_search
from scheduling.validation import (
    TaskShortfall,
    ViolationCode,
    task_shortfalls,
    validate_schedule,
    weighted_shortfall,
)

HIGH = Importance.HIGH
LOW = Importance.LOW


def instant(hour: int, minute: int = 0) -> datetime:
    """Build a UTC instant on the fixture day."""
    return datetime(2026, 11, 25, hour, minute, tzinfo=UTC)


def window(
    blocks: int,
    *tasks: Task,
    busy: tuple[BusyInterval, ...] = (),
    daily_max_minutes: int | None = None,
) -> ScheduleRequest:
    """Offer ``blocks`` study blocks from 14:00 UTC on the fixture day."""
    return ScheduleRequest(
        start_date=date(2026, 11, 25),
        timezone="America/New_York",
        now=instant(14),
        tasks=tasks,
        busy=busy,
        study_windows=(TimeInterval(instant(14), instant(14) + blocks * BLOCK),),
        daily_max_minutes=daily_max_minutes,
    )


def blocks(task_id: str, *starts: datetime) -> tuple[Session, ...]:
    """Build one 30-minute session per start."""
    return tuple(Session(task_id, start, start + BLOCK) for start in starts)


def brute_force_shortfall(request: ScheduleRequest) -> int:
    """Return the least weighted shortfall over every slot assignment.

    Independent of the solver: it tries every way of giving each open study
    block to one task or to none and keeps those the partial validator
    accepts. Only for requests with a handful of blocks.
    """
    windows = request.study_windows or ()
    starts: list[datetime] = []
    # Blocks sit on the request's half-hour grid, wherever the windows start.
    start = request.window_start
    while start + BLOCK <= request.window_end:
        if (
            start >= request.now
            and any(w.start <= start and start + BLOCK <= w.end for w in windows)
            and all(
                start + BLOCK <= busy.start or busy.end <= start
                for busy in request.busy
            )
        ):
            starts.append(start)
        start += BLOCK
    names = [task.id for task in request.tasks]
    best: int | None = None
    for choice in product([None, *names], repeat=len(starts)):
        sessions = [
            Session(task_id, start, start + BLOCK)
            for task_id, start in zip(choice, starts, strict=True)
            if task_id is not None
        ]
        if validate_schedule(request, sessions, partial=True):
            continue
        cost = weighted_shortfall(request, sessions)
        best = cost if best is None else min(best, cost)
    assert best is not None
    return best


class ImportanceTests(unittest.TestCase):
    """Importance is an optional task field with a fixed weight per level."""

    def test_defaults_to_normal_and_accepts_strings(self) -> None:
        """Old snapshots without importance decode as normal."""
        self.assertEqual(Task("a", instant(16), 30).importance, Importance.NORMAL)
        task = Task("a", instant(16), 30, importance=cast("Importance", "high"))
        self.assertIs(task.importance, HIGH)
        self.assertEqual(task.weight, IMPORTANCE_WEIGHTS[HIGH])

    def test_rejects_unknown_levels(self) -> None:
        """Only low, normal and high are meaningful."""
        with self.assertRaisesRegex(ValueError, "low, normal or high"):
            Task("a", instant(16), 30, importance=cast("Importance", "urgent"))

    def test_weights_rise_with_importance(self) -> None:
        """A more important block always costs more to leave out."""
        low, normal, high = (IMPORTANCE_WEIGHTS[level] for level in Importance)
        self.assertLess(low, normal)
        self.assertLess(normal, high)


class PartialValidationTests(unittest.TestCase):
    """The validator accepts under-allocation only in partial mode."""

    def setUp(self) -> None:
        """Two tasks compete for three blocks; prep must precede lab."""
        self.request = window(
            3,
            Task("prep", instant(15, 30), 60),
            Task("lab", instant(15, 30), 60, prerequisite_ids=("prep",)),
        )

    def test_partial_plans_may_fall_short_but_not_exceed(self) -> None:
        """Fewer blocks pass in partial mode only; more never pass."""
        short = blocks("prep", instant(14), instant(14, 30))
        self.assertEqual(validate_schedule(self.request, short, partial=True), ())
        self.assertIn(
            ViolationCode.EFFORT,
            {issue.code for issue in validate_schedule(self.request, short)},
        )
        extra = blocks("prep", instant(14), instant(14, 30), instant(15))
        self.assertIn(
            ViolationCode.EFFORT,
            {
                issue.code
                for issue in validate_schedule(self.request, extra, partial=True)
            },
        )

    def test_dependent_follows_the_prerequisites_planned_work(self) -> None:
        """A cut-short prerequisite still has to finish before its dependent."""
        before = (*blocks("prep", instant(14)), *blocks("lab", instant(14, 30)))
        self.assertEqual(validate_schedule(self.request, before, partial=True), ())
        after = (*blocks("lab", instant(14)), *blocks("prep", instant(14, 30)))
        self.assertIn(
            ViolationCode.PREREQUISITE,
            {
                issue.code
                for issue in validate_schedule(self.request, after, partial=True)
            },
        )
        skipped = blocks("lab", instant(14), instant(14, 30))
        self.assertEqual(validate_schedule(self.request, skipped, partial=True), ())

    def test_partial_mode_keeps_every_other_hard_rule(self) -> None:
        """Busy time, deadlines and daily limits apply to partial plans too."""
        request = replace(
            self.request,
            busy=(BusyInterval(instant(14), instant(14, 30)),),
            daily_max_minutes=30,
        )
        sessions = blocks("prep", instant(14), instant(15, 30))
        codes = {
            issue.code for issue in validate_schedule(request, sessions, partial=True)
        }
        self.assertTrue(
            {ViolationCode.BUSY, ViolationCode.DEADLINE, ViolationCode.DAILY_LIMIT}
            <= codes
        )

    def test_shortfalls_are_reported_per_task_in_minutes(self) -> None:
        """Planned minutes are capped at the remaining work."""
        request = window(3, Task("a", instant(16), 45), Task("b", instant(16), 60))
        sessions = blocks("a", instant(14))
        self.assertEqual(
            task_shortfalls(request, sessions),
            (
                TaskShortfall("a", Importance.NORMAL, 45, 30, 1),
                TaskShortfall("b", Importance.NORMAL, 60, 0, 2),
            ),
        )
        self.assertEqual(task_shortfalls(request, sessions)[0].missing_minutes, 15)
        self.assertEqual(weighted_shortfall(request, sessions), 3 * 3)


class TriageSolverTests(unittest.TestCase):
    """The triage solve plans the most important work it validly can."""

    def test_infeasible_work_gets_a_labelled_triage_plan(self) -> None:
        """High importance fits fully; the low task absorbs the shortfall."""
        request = window(
            3,
            Task("essay", instant(15, 30), 60, importance=HIGH),
            Task("quiz", instant(15, 30), 60, importance=LOW),
        )
        self.assertEqual(solve_schedule(request).status, SolveStatus.INFEASIBLE)
        result = solve_schedule(request, triage=True)
        self.assertEqual(result.status, SolveStatus.TRIAGE)
        self.assertEqual(result.shortfalls, (TaskShortfall("quiz", LOW, 60, 30, 1),))
        self.assertEqual(validate_schedule(request, result.sessions, partial=True), ())
        self.assertEqual(len(result.sessions), 3)
        self.assertEqual(solve_schedule(request, triage=True), result)

    def test_equal_importance_shortfall_falls_on_the_latest_deadline(self) -> None:
        """When the work is one block too much, the last-due task is the short one.

        The earlier deadline stays whole, whatever the task ids sort like (the
        demo's overload: Problem Set 3 then a 13 hour Take-Home Exam).
        """
        # The seeded demo's week: study 9 AM to 9 PM New York time, at most 4
        # hours a day, and the calendar's busy times. That leaves 16 hours
        # before the later deadline for 17 hours of work.
        first = datetime(2026, 12, 7, 14, tzinfo=UTC)
        study = tuple(
            TimeInterval(
                first + timedelta(days=day), first + timedelta(days=day, hours=12)
            )
            for day in range(14)
        )
        busy = (
            BusyInterval(
                first + timedelta(hours=1), first + timedelta(hours=2, minutes=15)
            ),
            BusyInterval(
                first + timedelta(days=1, hours=5), first + timedelta(days=1, hours=9)
            ),
            BusyInterval(
                first + timedelta(days=2, hours=1),
                first + timedelta(days=2, hours=2, minutes=15),
            ),
            BusyInterval(
                first + timedelta(days=3, hours=5), first + timedelta(days=3, hours=9)
            ),
        )
        for early_id, late_id in (("a-early", "z-late"), ("z-early", "a-late")):
            with self.subTest(early=early_id, late=late_id):
                request = ScheduleRequest(
                    start_date=date(2026, 12, 7),
                    timezone="America/New_York",
                    now=first + timedelta(hours=1),
                    tasks=(
                        Task(early_id, first + timedelta(days=3, hours=8), 240),
                        Task(late_id, first + timedelta(days=4), 780),
                    ),
                    busy=busy,
                    study_windows=study,
                    daily_max_minutes=240,
                )
                result = solve_schedule(request, triage=True)
                self.assertEqual(result.status, SolveStatus.TRIAGE)
                self.assertEqual(
                    [(item.task_id, item.missing_blocks) for item in result.shortfalls],
                    [(late_id, 2)],
                )

    def test_a_huge_request_drops_the_tie_break_to_stay_in_64_bits(self) -> None:
        """Past the cost limit plain importance weights apply and the plan is valid."""
        first = datetime(2026, 12, 7, 14, tzinfo=UTC)
        request = ScheduleRequest(
            start_date=date(2026, 12, 7),
            timezone="America/New_York",
            now=first,
            tasks=(
                Task("early", first + timedelta(hours=6), 240),
                Task("late", first + timedelta(hours=8), 240),
            ),
            study_windows=(TimeInterval(first, first + timedelta(hours=6)),),
        )
        with patch.object(solver, "_COST_LIMIT", 1):
            result = solve_schedule(request, triage=True)
        self.assertEqual(result.status, SolveStatus.TRIAGE)
        self.assertEqual(validate_schedule(request, result.sessions, partial=True), ())
        self.assertEqual(weighted_shortfall(request, result.sessions), 3 * 4)

    def test_importance_still_outranks_the_deadline_tie_break(self) -> None:
        """A high-importance late task keeps its time; the early low one is cut."""
        request = window(
            32,
            Task("early", instant(14) + 20 * BLOCK, 240, importance=LOW),
            Task("late", instant(14) + 33 * BLOCK, 780, importance=HIGH),
        )
        result = solve_schedule(request, triage=True)
        self.assertEqual(
            [(item.task_id, item.missing_blocks) for item in result.shortfalls],
            [("early", 2)],
        )

    def test_work_that_fits_is_an_ordinary_complete_plan(self) -> None:
        """Asking for triage never labels a complete plan as triage."""
        request = window(4, Task("a", instant(16), 60), Task("b", instant(16), 60))
        result = solve_schedule(request, triage=True)
        self.assertEqual(result.status, SolveStatus.FEASIBLE)
        self.assertEqual(result.shortfalls, ())
        self.assertEqual(validate_schedule(request, result.sessions), ())
        complete = solve_schedule(request)
        self.assertEqual(
            sorted(s.start for s in result.sessions),
            sorted(s.start for s in complete.sessions),
        )

    def test_weighted_shortfall_matches_brute_force(self) -> None:
        """Small mixed cases reach the exhaustive optimum."""
        cases = {
            "importance beats deadline": window(
                4,
                Task("early", instant(15), 60, importance=LOW),
                Task("late", instant(16), 90, importance=HIGH),
            ),
            "daily limit": window(
                5,
                Task("a", instant(17), 90),
                Task("b", instant(17), 60, importance=HIGH),
                daily_max_minutes=90,
            ),
            "busy time": window(
                5,
                Task("a", instant(15, 30), 60, importance=HIGH),
                Task("b", instant(16, 30), 90, importance=LOW),
                busy=(BusyInterval(instant(14, 30), instant(15)),),
            ),
            "prerequisite": window(
                4,
                Task("read", instant(16), 90, importance=LOW),
                Task(
                    "write",
                    instant(16),
                    60,
                    prerequisite_ids=("read",),
                    importance=HIGH,
                ),
                Task("other", instant(15), 60),
            ),
        }
        cases["off-grid window"] = replace(
            window(
                1,
                Task("a", instant(16), 60, importance=HIGH),
                Task("b", instant(16), 60),
            ),
            study_windows=(TimeInterval(instant(14, 10), instant(15, 40)),),
        )
        for name, request in cases.items():
            with self.subTest(name):
                result = solve_schedule(request, triage=True)
                self.assertEqual(result.status, SolveStatus.TRIAGE)
                self.assertEqual(
                    validate_schedule(request, result.sessions, partial=True), ()
                )
                self.assertEqual(
                    weighted_shortfall(request, result.sessions),
                    brute_force_shortfall(request),
                )

    def test_prerequisites_keep_their_order_when_cut_short(self) -> None:
        """A dependent never starts before its prerequisite's planned blocks."""
        request = window(
            3,
            Task("read", instant(15, 30), 60),
            Task("write", instant(15, 30), 60, prerequisite_ids=("read",)),
        )
        result = solve_schedule(request, triage=True)
        self.assertEqual(result.status, SolveStatus.TRIAGE)
        read = [s.end for s in result.sessions if s.task_id == "read"]
        write = [s.start for s in result.sessions if s.task_id == "write"]
        self.assertTrue(read and write)
        self.assertLessEqual(max(read), min(write))

    def test_no_study_time_still_gives_a_labelled_empty_plan(self) -> None:
        """Nothing fits: every task is reported as skipped."""
        request = window(
            2,
            Task("a", instant(16), 30, importance=HIGH),
            busy=(BusyInterval(instant(14), instant(15)),),
        )
        result = solve_schedule(request, triage=True)
        self.assertEqual(result.status, SolveStatus.TRIAGE)
        self.assertEqual(result.sessions, ())
        self.assertEqual(result.shortfalls, (TaskShortfall("a", HIGH, 30, 0, 1),))

    def test_out_of_time_triage_returns_the_validated_hint(self) -> None:
        """With no budget, the greedy hint is returned rather than nothing."""
        request = window(
            3,
            Task("read", instant(15, 30), 60),
            Task("write", instant(15, 30), 60, prerequisite_ids=("read",)),
        )
        for wall, work in ((0.0, None), (5.0, 0.0)):
            with (
                self.subTest(wall=wall, work=work),
                patch("scheduling.solver._relabel", return_value=None),
            ):
                result = solve_schedule(
                    request,
                    time_limit_seconds=wall,
                    deterministic_time_limit=work,
                    triage=True,
                )
                self.assertEqual(result.status, SolveStatus.TRIAGE)
                self.assertEqual(result.solver_status, "UNKNOWN")
                self.assertTrue(result.sessions)

    def test_out_of_time_triage_keeps_the_cheapest_hint(self) -> None:
        """A greedy hint that beats the relabelled flow hint is the fallback.

        The relabelled flow hint plans only prep (shortfall 9 + 1); greedy
        plans prep and extra (9). With time the solver finds the optimum
        (3: draft first with prep skipped), but not with no budget at all.
        """
        request = window(
            2,
            Task("prep", instant(15), 30),
            Task("draft", instant(14, 30), 30, ("prep",), importance=HIGH),
            Task("extra", instant(15), 30, importance=LOW),
        )
        result = solve_schedule(request, time_limit_seconds=0.0, triage=True)
        self.assertEqual(result.status, SolveStatus.TRIAGE)
        self.assertEqual(result.solver_status, "UNKNOWN")
        self.assertEqual(weighted_shortfall(request, result.sessions), 9)
        optimal = solve_schedule(request, triage=True)
        self.assertEqual(weighted_shortfall(request, optimal.sessions), 3)
        self.assertEqual(brute_force_shortfall(request), 3)

    def test_a_spent_budget_skips_the_improvement_phase(self) -> None:
        """The first search's plan is released when no budget is left."""
        request = window(
            3,
            Task("read", instant(15, 30), 60),
            Task("write", instant(15, 30), 60, prerequisite_ids=("read",)),
        )
        found: list[object] = []

        def spend_everything(
            request: ScheduleRequest,
            objective: _Objective,
            hint: dict[str, set[int]],
            stopper: _StopAtBound,
            limits: _Limits,
        ) -> _Search:
            """Run the real search but report the whole budget as used."""
            result = real_search(request, objective, hint, stopper, limits)
            found.append(result)
            return replace(result, deterministic_time=10.0)

        with (
            patch("scheduling.solver._relabel", return_value=None),
            patch("scheduling.solver._search", side_effect=spend_everything),
        ):
            result = solve_schedule(request, deterministic_time_limit=1.0, triage=True)
        self.assertEqual(len(found), 1)
        self.assertEqual(result.status, SolveStatus.TRIAGE)
        self.assertNotEqual(result.solver_status, "UNKNOWN")

    def test_large_triage_respects_the_time_budget(self) -> None:
        """A two-week overload with a prerequisite chain finishes in budget."""
        start = instant(5)
        tasks = tuple(
            Task(
                f"t{index}",
                start + timedelta(days=1 + index % 12, hours=index % 7),
                600 + 30 * index,
                prerequisite_ids=(f"t{index - 1}",) if index % 4 else (),
                importance=list(Importance)[index % 3],
            )
            for index in range(24)
        )
        request = ScheduleRequest(
            start_date=date(2026, 11, 25),
            timezone="America/New_York",
            now=start,
            tasks=tasks,
            daily_max_minutes=360,
        )
        result = solve_schedule(
            request, time_limit_seconds=5.0, deterministic_time_limit=2.0, triage=True
        )
        self.assertEqual(result.status, SolveStatus.TRIAGE)
        self.assertEqual(validate_schedule(request, result.sessions, partial=True), ())


class TriageReplanTests(unittest.TestCase):
    """Triage replans keep earlier blocks after the least shortfall."""

    def test_replan_keeps_blocks_and_reports_changes(self) -> None:
        """Earlier blocks that still fit are kept and the diff is reported."""
        request = window(
            3,
            Task("essay", instant(15, 30), 60, importance=HIGH),
            Task("quiz", instant(15, 30), 60, importance=LOW),
        )
        previous = (
            *blocks("quiz", instant(14)),
            *blocks("essay", instant(14, 30), instant(15)),
        )
        outcome = replan_schedule(request, previous_sessions=previous, triage=True)
        self.assertEqual(outcome.schedule.status, SolveStatus.TRIAGE)
        self.assertEqual(set(outcome.schedule.sessions), set(previous))
        self.assertIsNotNone(outcome.changes)


class TriageExplanationTests(unittest.TestCase):
    """The triage summary is calm, specific and deterministic."""

    def setUp(self) -> None:
        """Reading 9 and Quiz prep lose out to a high-importance essay."""
        self.request = window(
            4,
            Task("essay", instant(16), 60, importance=HIGH),
            Task("reading", instant(16), 120),
            Task("quiz", instant(16), 60, importance=LOW),
        )
        self.titles = {"essay": "Essay", "reading": "Reading 9", "quiz": "Quiz prep"}

    def test_names_each_shortfall_and_the_reason(self) -> None:
        """High work fits; partial and skipped work and the cause are named."""
        shortfalls = (
            TaskShortfall("reading", Importance.NORMAL, 120, 60, 2),
            TaskShortfall("quiz", LOW, 60, 0, 2),
        )
        self.assertEqual(
            explain_triage(self.request, shortfalls, self.titles),
            "Everything marked high priority fits. Reading 9 gets 1 hour of its "
            "2 hours, and Quiz prep is skipped. Here's why: the work due by "
            "Wed, Nov 25, 11:00 AM needs 4 hours, but only 2 hours of study "
            "time is free before then. You can change an assignment's priority "
            "and make the plan again.",
        )

    def test_only_low_priority_shortfalls_mean_everything_important_fits(
        self,
    ) -> None:
        """When only low-priority work is cut, the lead says so plainly."""
        request = replace(
            self.request,
            tasks=(
                Task("essay", instant(16), 60, importance=HIGH),
                Task("reading", instant(16), 60),
                Task("quiz", instant(16), 60, importance=LOW),
            ),
        )
        result = solve_schedule(request, triage=True)
        self.assertEqual(result.shortfalls, (TaskShortfall("quiz", LOW, 60, 0, 2),))
        text = explain_triage(request, result.shortfalls, self.titles)
        self.assertTrue(
            text.startswith("Everything important fits. Quiz prep is skipped. ")
        )
        self.assertIn(
            "Here's why: the work due by Wed, Nov 25, 11:00 AM needs 3 hours, "
            "but only 2 hours of study time is free before then.",
            text,
        )

    def test_high_priority_shortfall_does_not_claim_a_fit(self) -> None:
        """Order, not capacity, cuts a high task: neutral lead, combined reason."""
        request = window(
            3,
            Task("read", instant(15), 30, importance=HIGH),
            Task("essay", instant(14, 30), 30, ("read",), importance=HIGH),
            Task("quiz", instant(16), 30, importance=LOW),
        )
        result = solve_schedule(request, triage=True)
        self.assertEqual(result.status, SolveStatus.TRIAGE)
        self.assertEqual(
            [(item.importance, item.planned_minutes) for item in result.shortfalls],
            [(HIGH, 0)],
        )
        titles = {"read": "Read", "essay": "Essay", "quiz": "Quiz"}
        text = explain_triage(request, result.shortfalls, titles)
        self.assertTrue(
            text.startswith(
                "Not everything is in this plan, so the most important work "
                "comes first. "
            )
        )
        skipped = titles[result.shortfalls[0].task_id]
        self.assertIn(f"{skipped} is skipped. Here's why: no single deadline", text)
        self.assertIn("together limit this plan.", text)
        self.assertNotIn("Everything", text)


class TriageStoreTests(unittest.TestCase):
    """Stored triage versions are validated as partial plans, others as complete."""

    def setUp(self) -> None:
        """Use a fresh plan database and a half-planned request."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = PlanStore(Path(folder.name) / "plans.sqlite3")
        self.request = window(2, Task("a", instant(16), 90))
        self.sessions = blocks("a", instant(14), instant(14, 30))

    def version(self, *, triage: bool) -> StoredPlanVersion:
        """Build an unsaved version of the half-planned request."""
        return StoredPlanVersion(
            "owner", uuid4().hex, self.request, self.sessions, triage=triage
        )

    def test_triage_versions_round_trip_and_approve(self) -> None:
        """A partial plan saves, reads back labelled, and approves."""
        saved = self.store.save_draft(self.version(triage=True))
        self.assertEqual(self.store.get("owner", saved.version_id), saved)
        approved = self.store.approve("owner", saved.version_id, instant(14))
        self.assertTrue(approved.triage)

    def test_unlabelled_partial_plans_and_approved_drafts_are_refused(self) -> None:
        """Only an explicit triage label permits missing work."""
        with self.assertRaisesRegex(ValueError, "validation"):
            self.store.save_draft(self.version(triage=False))
        with self.assertRaisesRegex(ValueError, "approved"):
            self.store.save_draft(
                replace(self.version(triage=True), approved_at=instant(14))
            )
