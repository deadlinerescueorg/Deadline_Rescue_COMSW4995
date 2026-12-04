"""Tests for regrouping each day's study blocks into contiguous sessions.

The solver's objective depends only on which free blocks are used, how many
blocks each task gets and which previous blocks are kept, never on which task
fills an otherwise unretained block. So the contiguity post-pass may regroup
each local day's unretained blocks into one run per task without changing the
objective, provided deadlines and prerequisites still hold. These tests pin
that down, both on hand-built assignments and end to end on the evaluation
scenarios.
"""

import unittest
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from unittest.mock import patch
from zoneinfo import ZoneInfo

from evaluation.scheduling.cases import evaluation_cases
from evaluation.scheduling.run import (
    EVALUATION_DETERMINISTIC_LIMIT,
    EVALUATION_WALL_LIMIT_SECONDS,
)
from evaluation.scheduling.triage import triage_cases
from scheduling import solver
from scheduling.checkins import session_blocks
from scheduling.models import (
    BLOCK,
    BusyInterval,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.solver import (
    Assignment,
    SolveResult,
    SolveStatus,
    solve_schedule,
)
from scheduling.validation import validate_schedule

NEW_YORK = ZoneInfo("America/New_York")


def local(day: int, hour: int, minute: int = 0) -> datetime:
    """Return a New York wall-clock time in December 2026 as a UTC instant."""
    return datetime.combine(
        date(2026, 12, day), time(hour, minute), NEW_YORK
    ).astimezone(UTC)


def four_tasks() -> ScheduleRequest:
    """Build a four-task, 28-block New York request with a 4-hour daily limit."""
    return ScheduleRequest(
        start_date=date(2026, 12, 3),
        timezone="America/New_York",
        now=local(3, 9),
        tasks=(
            Task("essay", local(5, 23), 240),
            Task("pset", local(6, 12), 300),
            Task("read", local(8, 17), 180),
            Task("lab", local(7, 9), 120),
        ),
        daily_max_minutes=240,
    )


def one_morning(*tasks: Task) -> ScheduleRequest:
    """Build a request whose only study time is 09:00-11:00 on December 3."""
    return ScheduleRequest(
        start_date=date(2026, 12, 3),
        timezone="America/New_York",
        now=local(3, 8),
        tasks=tasks,
        study_windows=(TimeInterval(local(3, 9), local(3, 11)),),
    )


def block(index: int) -> datetime:
    """Return the start of the index-th block of ``one_morning``'s window."""
    return local(3, 9) + index * BLOCK


def as_assignment(
    request: ScheduleRequest, sessions: Sequence[Session], *, triage: bool = False
) -> Assignment:
    """Map sessions back onto the solver's slot indexes."""
    index_of = {
        start: index
        for index, start in enumerate(solver._slots(request, triage=triage).starts)
    }
    assignment: Assignment = {}
    for session in sessions:
        assignment.setdefault(session.task_id, set()).add(index_of[session.start])
    return assignment


def task_days(request: ScheduleRequest, sessions: Sequence[Session]) -> Counter[str]:
    """Count sessions per (task, local day) after merging back-to-back blocks."""
    zone = ZoneInfo(request.timezone)
    return Counter(
        f"{session.task_id}@{session.start.astimezone(zone).date()}"
        for session in session_blocks(sessions)
    )


def unchanged_post_pass(
    _request: ScheduleRequest,
    _objective: "solver._Objective",
    assignment: Assignment,
) -> Assignment:
    """Stand in for the post-pass to recover the solver's original plan."""
    return assignment


class ContiguousSessionsTests(unittest.TestCase):
    """Each task's blocks on a local day form one run where the rules allow."""

    def test_four_task_request_has_one_session_per_task_and_day(self) -> None:
        """The reviewer's 28-block request no longer switches every half hour."""
        request = four_tasks()
        result = solve_schedule(request)
        self.assertIn(result.status, (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL))
        self.assertEqual(len(result.sessions), 28)
        sessions = task_days(request, result.sessions)
        self.assertEqual([key for key, count in sessions.items() if count > 1], [])

    def test_regroups_a_day_in_deadline_order(self) -> None:
        """Interleaved blocks become runs, the earliest deadline first."""
        request = one_morning(
            Task("late", local(3, 23), 60), Task("soon", local(3, 12), 60)
        )
        slots = solver._slots(request)
        objective = solver._Objective.build(request, slots, ())
        before: Assignment = {"late": {0, 2}, "soon": {1, 3}}
        after = solver._contiguous(request, objective, before)
        self.assertEqual(after, {"soon": {0, 1}, "late": {2, 3}})
        self.assertEqual(objective.value(after), objective.value(before))

    def test_never_splits_a_session_across_a_gap(self) -> None:
        """A day is kept unless regrouping it leaves fewer sessions.

        With 10:00-10:30 busy, deadline order would hand "late" the blocks on
        both sides of the gap: four sessions instead of three.
        """
        request = ScheduleRequest(
            start_date=date(2026, 12, 3),
            timezone="America/New_York",
            now=local(3, 8),
            tasks=(
                Task("late", local(3, 13), 60),
                Task("soon", local(3, 12), 30),
                Task("other", local(3, 14), 30),
            ),
            busy=(BusyInterval(local(3, 10), local(3, 10, 30)),),
            study_windows=(TimeInterval(local(3, 9), local(3, 11, 30)),),
        )
        slots = solver._slots(request)
        self.assertEqual(len(slots.starts), 4)
        objective = solver._Objective.build(request, slots, ())
        before: Assignment = {"late": {0, 1}, "soon": {2}, "other": {3}}
        self.assertEqual(solver._contiguous(request, objective, before), before)

    def test_retained_blocks_stay_with_their_task(self) -> None:
        """A kept previous block is pinned; only unretained blocks are regrouped."""
        request = one_morning(
            Task("late", local(3, 23), 60), Task("soon", local(3, 12), 60)
        )
        slots = solver._slots(request)
        previous = (Session("late", block(2), block(3)),)
        objective = solver._Objective.build(request, slots, previous)
        before: Assignment = {"late": {0, 2}, "soon": {1, 3}}
        after = solver._contiguous(request, objective, before)
        self.assertEqual(after, {"soon": {0, 1}, "late": {2, 3}})
        self.assertEqual(objective.value(after), objective.value(before))
        pinned = solver._contiguous(
            request, objective, {"late": {2, 3}, "soon": {0, 1}}
        )
        self.assertIn(2, pinned["late"])

    def test_prerequisite_comes_first_even_with_a_later_deadline(self) -> None:
        """Triage horizons are not tightened, so order follows prerequisites."""
        request = one_morning(
            Task("prep", local(3, 13), 60),
            Task("lab", local(3, 12), 30, prerequisite_ids=("prep",)),
            Task("other", local(3, 23), 30),
        )
        slots = solver._slots(request, triage=True)
        objective = solver._Objective.build(request, slots, (), triage=True)
        before: Assignment = {"prep": {0, 2}, "other": {1}, "lab": {3}}
        after = solver._contiguous(request, objective, before)
        self.assertEqual(after, {"prep": {0, 1}, "lab": {2}, "other": {3}})

    def test_keeps_a_day_whose_regrouping_would_miss_a_deadline(self) -> None:
        """A day stays as planned when regrouping it would break a deadline.

        For ordering only, prerequisite horizons are tightened by the
        dependent's full need, so "prep" ranks before the urgent "soon"; that
        order would push "soon" past its deadline, so the day is kept.
        """
        request = one_morning(
            Task("soon", local(3, 9, 30), 30),
            Task("prep", local(3, 11), 30),
            Task("lab", local(3, 10, 30), 120, prerequisite_ids=("prep",)),
        )
        slots = solver._slots(request, triage=True)
        objective = solver._Objective.build(request, slots, (), triage=True)
        before: Assignment = {"soon": {0}, "prep": {1}, "lab": {2}}
        self.assertEqual(solver._contiguous(request, objective, before), before)

    def test_blocks_across_local_midnight_stay_put(self) -> None:
        """A block straddling local midnight counts toward two days; it is pinned.

        Local days are shifted 15 minutes past the UTC block grid (as in the
        solver's own straddling test), so the 00:00-00:30 block crosses a
        day boundary. The day before it is still regrouped; the day after
        already has one session per task.
        """
        start = datetime(2026, 12, 3, 22, 30, tzinfo=UTC)
        request = ScheduleRequest(
            start_date=date(2026, 12, 3),
            timezone="UTC",
            now=start,
            tasks=(
                Task("late", start + 20 * BLOCK, 120),
                Task("soon", start + 10 * BLOCK, 60),
            ),
            study_windows=(TimeInterval(start, start + 6 * BLOCK),),
        )
        shifted = [
            (day, begin + BLOCK / 2, end + BLOCK / 2)
            for day, begin, end in request.local_days()
        ]
        with patch.object(
            ScheduleRequest, "local_days", side_effect=lambda: iter(shifted)
        ):
            slots = solver._slots(request)
        self.assertEqual(slots.days, (0, 0, 0, -1, 1, 1))
        objective = solver._Objective.build(request, slots, ())
        before: Assignment = {"late": {0, 2, 3, 5}, "soon": {1, 4}}
        after = solver._contiguous(request, objective, before)
        self.assertEqual(after, {"soon": {0, 4}, "late": {1, 2, 3, 5}})
        self.assertEqual(objective.value(after), objective.value(before))

    def test_an_invalid_post_pass_falls_back_to_the_original_plan(self) -> None:
        """Revalidation guards the post-pass; a failure keeps the solver's plan."""
        request = four_tasks()
        with patch.object(solver, "_contiguous", unchanged_post_pass):
            original = solve_schedule(request)

        def broken(
            _request: ScheduleRequest,
            _objective: "solver._Objective",
            assignment: Assignment,
        ) -> Assignment:
            """Give every block to one task, which breaks counts and deadlines."""
            return {"essay": set().union(*assignment.values())}

        with patch.object(solver, "_contiguous", broken):
            guarded = solve_schedule(request)
        self.assertEqual(guarded, original)


class ObjectiveUnchangedTests(unittest.TestCase):
    """End to end, the post-pass never changes what the objective measures."""

    def assert_same_objective(
        self,
        request: ScheduleRequest,
        previous: Sequence[Session],
        before: SolveResult,
        after: SolveResult,
        *,
        triage: bool,
    ) -> None:
        """Compare two results' statuses, used blocks and objective values."""
        self.assertEqual(after.status, before.status)
        self.assertEqual(after.shortfalls, before.shortfalls)
        if before.status in (SolveStatus.INFEASIBLE, SolveStatus.UNRESOLVED):
            return
        self.assertEqual(validate_schedule(request, after.sessions, partial=triage), ())
        self.assertEqual(
            sorted(s.start for s in after.sessions),
            sorted(s.start for s in before.sessions),
        )
        self.assertEqual(
            Counter(s.task_id for s in after.sessions),
            Counter(s.task_id for s in before.sessions),
        )
        kept = {(s.task_id, s.start) for s in previous}
        self.assertEqual(
            {(s.task_id, s.start) for s in after.sessions} & kept,
            {(s.task_id, s.start) for s in before.sessions} & kept,
        )
        slots = solver._slots(request, triage=triage)
        objective = solver._Objective.build(request, slots, previous, triage=triage)
        self.assertEqual(
            objective.value(as_assignment(request, after.sessions, triage=triage)),
            objective.value(as_assignment(request, before.sessions, triage=triage)),
        )

    def solve_both(
        self,
        request: ScheduleRequest,
        previous: Sequence[Session],
        *,
        triage: bool,
    ) -> tuple[SolveResult, SolveResult]:
        """Solve with the post-pass disabled and enabled, deterministically."""

        def run() -> SolveResult:
            return solve_schedule(
                request,
                preferred_sessions=previous,
                time_limit_seconds=EVALUATION_WALL_LIMIT_SECONDS,
                deterministic_time_limit=EVALUATION_DETERMINISTIC_LIMIT,
                triage=triage,
            )

        with patch.object(solver, "_contiguous", unchanged_post_pass):
            before = run()
        return before, run()

    def test_evaluation_scenarios_keep_their_objective(self) -> None:
        """Development and held-out replans keep statuses, blocks and cost."""
        for case in evaluation_cases():
            with self.subTest(case.case_id):
                before, after = self.solve_both(
                    case.request, case.previous, triage=False
                )
                self.assert_same_objective(
                    case.request, case.previous, before, after, triage=False
                )

    def test_triage_scenarios_keep_their_objective(self) -> None:
        """Triage plans keep their shortfalls, blocks and cost."""
        for case in triage_cases():
            with self.subTest(case.case_id):
                before, after = self.solve_both(case.request, (), triage=True)
                self.assert_same_objective(case.request, (), before, after, triage=True)

    def test_four_task_request_keeps_its_objective(self) -> None:
        """The reviewer's request: fewer sessions at exactly the same cost."""
        request = four_tasks()
        before, after = self.solve_both(request, (), triage=False)
        self.assert_same_objective(request, (), before, after, triage=False)
        self.assertLess(
            len(session_blocks(after.sessions)), len(session_blocks(before.sessions))
        )


if __name__ == "__main__":
    unittest.main()
