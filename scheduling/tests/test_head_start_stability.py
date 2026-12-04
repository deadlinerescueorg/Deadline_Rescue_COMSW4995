"""Head starts stay put on a replan that changes nothing, at no cost to quality.

Two head starts often cost exactly the same per day, so which of them gets
each block is a tie. The solver breaks that tie toward each head start's
previous blocks with a bonus smaller than any quality difference, so a
no-change replan reports no moves, and on every request the replan's quality
is exactly what it is without the bonus.
"""

import unittest
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from ortools.sat.python import cp_model

from evaluation.scheduling.head_start import head_start_cases
from evaluation.scheduling.run import (
    EVALUATION_DETERMINISTIC_LIMIT,
    EVALUATION_WALL_LIMIT_SECONDS,
)
from scheduling import solver
from scheduling.models import (
    BLOCK,
    Importance,
    ScheduleRequest,
    Session,
    Task,
    normalize_future_sessions,
)
from scheduling.replan import PlanDiff, replan_schedule
from scheduling.solver import SolveResult, SolveStatus, solve_schedule
from scheduling.tests.test_contiguity import as_assignment
from scheduling.tests.test_head_start import Picks, day, request
from scheduling.validation import weighted_shortfall

PLANNED = (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL, SolveStatus.TRIAGE)
HIGH = Importance.HIGH


def two_and_two() -> ScheduleRequest:
    """Two tasks due inside the window and two head starts that tie on cost."""
    return request(
        Task("quiz", day(3), 240),
        Task("essay", day(6), 360),
        Task("thesis", day(28), 1200),
        Task("project", day(30), 1200),
    )


def solve(
    plan: ScheduleRequest, previous: Sequence[Session] = (), *, triage: bool = False
) -> SolveResult:
    """Solve reproducibly, keeping ``previous`` blocks where possible."""
    return solve_schedule(
        plan,
        preferred_sessions=previous,
        time_limit_seconds=EVALUATION_WALL_LIMIT_SECONDS,
        deterministic_time_limit=EVALUATION_DETERMINISTIC_LIMIT,
        triage=triage,
    )


def at(hour: int, minute: int = 0) -> datetime:
    """Return a UTC time on the window's second day."""
    return day(1, hour) + timedelta(minutes=minute)


class NoChangeReplanTests(unittest.TestCase):
    """Replanning the same request from its own plan changes nothing."""

    def test_two_head_starts_do_not_swap_blocks(self) -> None:
        """The reviewer's repro: no Thesis/Project swaps, so no moves at all."""
        plan = two_and_two()
        first = solve_schedule(plan)
        self.assertIn(first.status, PLANNED)
        outcome = replan_schedule(plan, previous_sessions=first.sessions)
        self.assertEqual(outcome.changes, PlanDiff())
        self.assertEqual(outcome.schedule.sessions, first.sessions)

    def test_head_start_cases_replan_without_moves(self) -> None:
        """Every evaluation snapshot replans onto itself."""
        for case in head_start_cases():
            with self.subTest(case.case_id):
                first = solve(case.request)
                triage = first.status is SolveStatus.INFEASIBLE
                if triage:
                    first = solve(case.request, triage=True)
                again = solve(case.request, first.sessions, triage=triage)
                self.assertEqual(again.sessions, first.sessions)

    def test_kept_head_start_still_yields_to_new_deadline_work(self) -> None:
        """New work due tomorrow morning takes head-start time, as before."""
        plan = two_and_two()
        first = solve_schedule(plan)
        later = replace(plan, tasks=(*plan.tasks, Task("lab", at(9), 600)))
        outcome = replan_schedule(later, previous_sessions=first.sessions)
        self.assertIn(outcome.schedule.status, PLANNED)
        lab = [s for s in outcome.schedule.sessions if s.task_id == "lab"]
        self.assertEqual(len(lab), 20)


class TieBreakArithmeticTests(unittest.TestCase):
    """The bonus is smaller than any quality step, however many blocks it keeps."""

    plan = request(Task("thesis", day(28), 600))

    def objectives(
        self, previous: Sequence[Session]
    ) -> tuple["solver._Objective", "solver._Objective", dict[datetime, int]]:
        """Build the objective with and without ``previous`` and a slot index."""
        slots = solver._slots(self.plan)
        index = {start: number for number, start in enumerate(slots.starts)}
        with_previous = solver._Objective.build(self.plan, slots, previous)
        return with_previous, solver._Objective.build(self.plan, slots, ()), index

    def thesis(self, *starts: datetime) -> list[Session]:
        """Return one head-start block of the thesis at each start."""
        return [Session("thesis", start, start + BLOCK) for start in starts]

    def test_keeping_three_blocks_never_buys_one_unit_of_quality(self) -> None:
        """Three kept blocks an hour's wait dearer in all still lose.

        A bonus of 1 per kept block on quality merely doubled would let these
        three (+1 quality, -3 bonus) beat the cheaper plan.
        """
        dearer = (at(9, 30), at(10, 30), at(12))
        cheaper = (at(9), at(10), at(11))
        objective, plain, index = self.objectives(self.thesis(*dearer))
        kept = {"thesis": {index[start] for start in dearer}}
        best = {"thesis": {index[start] for start in cheaper}}
        self.assertEqual(plain.value(kept), plain.value(best) + 1)
        self.assertGreater(objective.value(kept), objective.value(best))

    def test_equal_quality_prefers_the_previous_blocks(self) -> None:
        """Same hours, so same quality: the previous half-hours win the tie."""
        previous = (at(9, 30), at(10, 30), at(11, 30))
        other = (at(9), at(10), at(11))
        objective, plain, index = self.objectives(self.thesis(*previous))
        kept = {"thesis": {index[start] for start in previous}}
        moved = {"thesis": {index[start] for start in other}}
        self.assertEqual(plain.value(kept), plain.value(moved))
        self.assertLess(objective.value(kept), objective.value(moved))

    def test_nothing_to_keep_leaves_every_weight_unchanged(self) -> None:
        """Without previous head-start blocks the costs are the unscaled ones.

        One block at 09:00 on the second day: 33 hours of waiting, an
        earlier-day cost of 12, and nine of the ten target blocks missed at
        668 each (a normal-priority head start); no day is past four hours.
        """
        objective, _, index = self.objectives(())
        self.assertEqual(objective.scale, 1)
        self.assertEqual(objective.value({"thesis": {index[at(9)]}}), 33 + 12 + 9 * 668)


class ScaledObjectiveTests(unittest.TestCase):
    """The flow, CP-SAT and the post-pass all see the same scaled objective."""

    def cases(self) -> list[tuple[str, ScheduleRequest, list[Session], bool]]:
        """Replans with previous head-start blocks: complete and triage."""
        plan = two_and_two()
        first = solve_schedule(plan)
        tight = replace(plan, daily_max_minutes=180)
        overloaded = replace(
            tight, tasks=(*tight.tasks, Task("exam", day(2), 900, importance=HIGH))
        )
        heavy = request(
            Task("quiz", day(3), 240),
            Task("essay", day(4), 600),
            Task("thesis", day(20), 2400),
            Task("project", day(22), 2400),
        )
        busy = solve_schedule(heavy)
        return [
            ("complete", plan, list(first.sessions), False),
            ("days past four hours", heavy, list(busy.sessions), False),
            ("triage", overloaded, list(first.sessions), True),
        ]

    def test_every_part_scores_a_plan_alike(self) -> None:
        """The flow's cost and CP-SAT's objective equal the shared evaluator."""
        for label, plan, previous, triage in self.cases():
            with self.subTest(label):
                slots = solver._slots(plan, triage=triage)
                objective = solver._Objective.build(
                    plan, slots, previous, triage=triage
                )
                self.assertGreater(objective.scale, 1)
                flow = solver._flow_assignment(plan, slots, objective)
                assert flow is not None
                assignment, cost = flow
                self.assertEqual(objective.value(assignment), cost)
                encoding = solver._encode(plan, slots, objective)
                encoding.add_hint(assignment)
                search = cp_model.CpSolver()
                search.parameters.num_workers = 1
                search.parameters.max_deterministic_time = 1.0
                search.solve(encoding.model)
                found = {
                    task_id: {
                        index
                        for index, chosen in enumerate(row)
                        if search.boolean_value(chosen)
                    }
                    for task_id, row in encoding.choices.items()
                }
                self.assertEqual(round(search.objective_value), objective.value(found))

    def test_post_pass_keeps_previous_head_start_blocks(self) -> None:
        """Other blocks that day regroup around a kept head-start block."""
        plan = request(Task("quiz", day(3), 60), Task("thesis", day(28), 600))
        slots = solver._slots(plan)
        index = {start: number for number, start in enumerate(slots.starts)}
        previous = [Session("thesis", at(9), at(9, 30))]
        objective = solver._Objective.build(plan, slots, previous)
        mixed = {
            "thesis": {index[at(9)], index[at(10)]},
            "quiz": {index[at(9, 30)], index[at(10, 30)]},
        }
        regrouped = solver._contiguous(plan, objective, mixed)
        self.assertEqual(
            regrouped,
            {
                "thesis": {index[at(9)], index[at(10, 30)]},
                "quiz": {index[at(9, 30)], index[at(10)]},
            },
        )
        self.assertEqual(objective.value(regrouped), objective.value(mixed))

    def test_a_slot_listed_for_many_head_starts_counts_once(self) -> None:
        """A malformed previous plan cannot inflate the scale past its slots."""
        plan = two_and_two()
        previous = [
            Session(task_id, at(9), at(9, 30)) for task_id in ("thesis", "project")
        ]
        objective = solver._Objective.build(plan, solver._slots(plan), previous)
        self.assertEqual(objective.scale, 2)


class SameQualityTests(unittest.TestCase):
    """The tie-break never changes the quality of the plan it picks."""

    def quality(
        self,
        plan: ScheduleRequest,
        previous: Sequence[Session],
        result: SolveResult,
        *,
        triage: bool,
    ) -> int:
        """Score a plan by the objective without any head-start preference."""
        paced = plan.head_start_targets()
        objective = solver._Objective.build(
            plan,
            solver._slots(plan, triage=triage),
            [s for s in previous if s.task_id not in paced],
            triage=triage,
        )
        return objective.value(as_assignment(plan, result.sessions, triage=triage))

    def assert_same_quality(
        self, plan: ScheduleRequest, previous: Sequence[Session]
    ) -> None:
        """Replan with and without previous head-start blocks; compare scores."""
        paced = plan.head_start_targets()
        without = [s for s in previous if s.task_id not in paced]
        triage = solve(plan, without).status is SolveStatus.INFEASIBLE
        kept = solve(plan, previous, triage=triage)
        fresh = solve(plan, without, triage=triage)
        self.assertEqual(kept.status, fresh.status)
        self.assertEqual(
            self.quality(plan, previous, kept, triage=triage),
            self.quality(plan, previous, fresh, triage=triage),
        )
        if triage:
            self.assertEqual(
                weighted_shortfall(plan, kept.sessions),
                weighted_shortfall(plan, fresh.sessions),
            )

    def test_evaluation_snapshots_and_their_next_days(self) -> None:
        """Same request, the next morning, and a new deadline: equal quality."""
        for case in head_start_cases():
            plan = case.request
            first = solve(plan)
            if first.status is SolveStatus.INFEASIBLE:
                first = solve(plan, triage=True)
            tomorrow = replace(plan, now=plan.now + timedelta(days=1))
            due = plan.now + timedelta(days=2)
            busier = replace(plan, tasks=(*plan.tasks, Task("new", due, 300)))
            for label, changed in (
                ("same", plan),
                ("tomorrow", tomorrow),
                ("busier", busier),
            ):
                with self.subTest(case=case.case_id, change=label):
                    previous = normalize_future_sessions(first.sessions, changed.now)
                    self.assert_same_quality(
                        changed, sorted(previous, key=lambda s: (s.start, s.task_id))
                    )

    def test_random_requests_with_shifted_previous_plans(self) -> None:
        """Previous head-start blocks an hour off their best slot cost nothing."""
        rng = Picks(20261204)
        zones = ("UTC", "America/New_York", "Asia/Kathmandu")
        for number in range(12):
            zone = zones[number % len(zones)]
            first_day = date(2026, 10, 19) + timedelta(days=number % 9)
            start = datetime.combine(first_day, datetime.min.time(), ZoneInfo(zone))
            tasks = [
                Task(
                    f"due-{index}",
                    start + timedelta(hours=rng.between(10, 14 * 24)),
                    30 * rng.between(1, 24),
                )
                for index in range(rng.between(1, 4))
            ] + [
                Task(
                    f"later-{index}",
                    start + timedelta(days=rng.between(15, 60)),
                    30 * rng.between(1, 120),
                    importance=rng.choice(tuple(Importance)),
                )
                for index in range(rng.between(2, 4))
            ]
            plan = ScheduleRequest(
                first_day,
                zone,
                start.astimezone(UTC),
                tuple(tasks),
                daily_max_minutes=rng.choice((None, 240, 480)),
            )
            first = solve(plan)
            if first.status is SolveStatus.INFEASIBLE:
                first = solve(plan, triage=True)
            # Swap the head starts' tasks and shift them, so keeping them
            # would sometimes cost quality the tie-break must not pay.
            paced = sorted(plan.head_start_targets())
            shifted = [
                replace(
                    s,
                    task_id=paced[(paced.index(s.task_id) + 1) % len(paced)],
                    start=s.start + timedelta(hours=1),
                    end=s.end + timedelta(hours=1),
                )
                if s.task_id in paced
                else s
                for s in first.sessions
            ]
            with self.subTest(case=number, zone=zone):
                self.assert_same_quality(plan, first.sessions)
                self.assert_same_quality(plan, shifted)


if __name__ == "__main__":
    unittest.main()
