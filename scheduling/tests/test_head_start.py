"""Head starts: a fair share of work due after the 14-day window, planned now.

A task due after the window gets a soft target of blocks inside it, in
proportion to how much of the time until its deadline the window covers. The
target never displaces in-window work, never lands at night or pushes a day
past six hours, and the validator treats it as a goal, not a requirement.
"""

import unittest
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import TypeVar
from zoneinfo import ZoneInfo

from scheduling.explain import explain_head_starts
from scheduling.models import (
    BLOCK,
    Importance,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.replan import replan_schedule
from scheduling.solver import SolveStatus, is_night, solve_schedule
from scheduling.validation import (
    ViolationCode,
    head_start_progress,
    task_shortfalls,
    validate_schedule,
    weighted_shortfall,
)

START = date(2026, 12, 7)
WINDOW_START = datetime(2026, 12, 7, tzinfo=UTC)
PLANNED = (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL)


def day(offset: int, hour: int = 0) -> datetime:
    """Return ``hour`` o'clock UTC on the window's ``offset``-th day."""
    return WINDOW_START + timedelta(days=offset, hours=hour)


def request(
    *tasks: Task,
    now: datetime = WINDOW_START,
    study_windows: tuple[TimeInterval, ...] | None = None,
    daily_max_minutes: int | None = None,
) -> ScheduleRequest:
    """Build a UTC request for the fixture window."""
    return ScheduleRequest(
        START,
        "UTC",
        now,
        tasks,
        study_windows=study_windows,
        daily_max_minutes=daily_max_minutes,
    )


def daily(start_hour: int, end_hour: int) -> tuple[TimeInterval, ...]:
    """Offer the same study hours on each of the 14 days."""
    return tuple(
        TimeInterval(day(offset, start_hour), day(offset, end_hour))
        for offset in range(14)
    )


def blocks_of(sessions: tuple[Session, ...], task_id: str) -> list[Session]:
    """Return one task's blocks in time order."""
    return sorted(
        (session for session in sessions if session.task_id == task_id),
        key=lambda session: session.start,
    )


class TargetTests(unittest.TestCase):
    """The pro-rata target is input data, shared by solver and validator."""

    def test_target_is_the_windows_share_of_the_time_until_due(self) -> None:
        """Fourteen of 28 days is half the work; 14 of 21 days rounds up."""
        plan = request(
            Task("thesis", day(28), 2400),
            Task("essay", day(21), 60),
            Task("reading", day(42), 600),
        )
        self.assertEqual(
            plan.head_start_targets(), {"thesis": 40, "essay": 2, "reading": 7}
        )

    def test_window_share_counts_from_now(self) -> None:
        """Later in the window, less of it remains to share."""
        plan = request(Task("thesis", day(28), 2400), now=day(7))
        # 7 of the 21 days still to come: a third of 80 blocks, rounded up.
        self.assertEqual(plan.head_start_targets(), {"thesis": 27})

    def test_only_independent_work_due_after_the_window_is_paced(self) -> None:
        """In-window, finished and prerequisite-linked tasks keep their rules."""
        plan = request(
            Task("soon", day(3), 120),
            Task("done", day(30), 0),
            Task("outline", day(25), 60),
            Task("paper", day(30), 120, ("outline",)),
            Task("project", day(15), 90),
            Task("at-end", day(14), 30),
        )
        self.assertEqual(plan.head_start_targets(), {"project": 3})


class SolverTests(unittest.TestCase):
    """The solver plans the target softly, below every in-window rule."""

    def test_lone_project_gets_its_fair_share_in_daytime(self) -> None:
        """Nothing else is due, so the whole target fits, never at night."""
        plan = request(Task("thesis", day(28), 2400))
        result = solve_schedule(plan)
        self.assertIn(result.status, PLANNED)
        self.assertEqual(len(blocks_of(result.sessions, "thesis")), 40)
        self.assertFalse(
            any(is_night(session.start, "UTC") for session in result.sessions)
        )
        self.assertEqual(validate_schedule(plan, result.sessions), ())

    def test_head_start_never_displaces_in_window_work(self) -> None:
        """A full window keeps every in-window block and plans no head start."""
        plan = request(
            Task("weekly", day(13, 23), 14 * 60),
            Task("thesis", day(28), 2400),
            daily_max_minutes=60,
        )
        result = solve_schedule(plan)
        self.assertIn(result.status, PLANNED)
        self.assertEqual(len(blocks_of(result.sessions, "weekly")), 28)
        self.assertEqual(blocks_of(result.sessions, "thesis"), [])
        self.assertEqual(validate_schedule(plan, result.sessions), ())

    def test_infeasible_in_window_work_stays_infeasible(self) -> None:
        """A head start cannot rescue, or cause, an infeasible window."""
        plan = request(
            Task("weekly", day(13, 23), 15 * 60),
            Task("thesis", day(28), 2400),
            daily_max_minutes=60,
        )
        self.assertEqual(solve_schedule(plan).status, SolveStatus.INFEASIBLE)

    def test_head_start_never_pushes_a_day_past_six_hours(self) -> None:
        """Five hours of daily deadline work leaves room for one more hour."""
        tasks = [Task(f"due-{offset}", day(offset, 20), 300) for offset in range(14)]
        plan = request(
            *tasks, Task("thesis", day(28), 2400), study_windows=daily(8, 20)
        )
        result = solve_schedule(plan)
        self.assertIn(result.status, PLANNED)
        load = Counter(session.start.date() for session in result.sessions)
        self.assertLessEqual(max(load.values()), 12)
        self.assertEqual(len(blocks_of(result.sessions, "thesis")), 28)
        self.assertEqual(validate_schedule(plan, result.sessions), ())

    def test_no_head_start_at_night(self) -> None:
        """Only late-night study time is free, so the target waits."""
        plan = request(Task("thesis", day(28), 2400), study_windows=daily(0, 2))
        result = solve_schedule(plan)
        self.assertIn(result.status, PLANNED)
        self.assertEqual(result.sessions, ())

    def test_deadline_work_comes_before_the_head_start(self) -> None:
        """Where blocks are interchangeable, work due soon goes first."""
        plan = request(Task("quiz", day(3), 240), Task("thesis", day(28), 2400))
        result = solve_schedule(plan)
        quiz = blocks_of(result.sessions, "quiz")
        thesis = blocks_of(result.sessions, "thesis")
        self.assertEqual((len(quiz), len(thesis)), (8, 40))
        self.assertLessEqual(quiz[-1].end, thesis[0].start)

    def test_more_important_head_start_wins_scarce_time(self) -> None:
        """Importance breaks ties between head starts competing for room."""
        plan = request(
            Task("hobby", day(28), 2400, importance=Importance.LOW),
            Task("thesis", day(28), 2400, importance=Importance.HIGH),
            study_windows=daily(9, 10),
        )
        result = solve_schedule(plan)
        self.assertEqual(len(blocks_of(result.sessions, "thesis")), 28)
        self.assertEqual(blocks_of(result.sessions, "hobby"), [])

    def test_triage_shortfall_ignores_head_starts(self) -> None:
        """Overloaded in-window work is cut exactly as without the project."""
        tasks = (
            Task("high", day(7), 7 * 60, importance=Importance.HIGH),
            Task("low", day(13, 23), 14 * 60, importance=Importance.LOW),
        )
        alone = request(*tasks, daily_max_minutes=60)
        paced = request(*tasks, Task("thesis", day(28), 2400), daily_max_minutes=60)
        expected = solve_schedule(alone, triage=True)
        result = solve_schedule(paced, triage=True)
        self.assertEqual(result.status, SolveStatus.TRIAGE)
        self.assertEqual(
            weighted_shortfall(paced, result.sessions),
            weighted_shortfall(alone, expected.sessions),
        )
        self.assertEqual([item.task_id for item in result.shortfalls], ["low"])
        self.assertEqual(blocks_of(result.sessions, "thesis"), [])

    def test_triage_with_room_plans_the_head_start(self) -> None:
        """Triage without a shortfall is an ordinary plan with its head start."""
        plan = request(Task("quiz", day(3), 240), Task("thesis", day(28), 2400))
        result = solve_schedule(plan, triage=True)
        self.assertIn(result.status, PLANNED)
        self.assertEqual(len(blocks_of(result.sessions, "thesis")), 40)

    def test_head_start_composes_with_prerequisites(self) -> None:
        """CP-SAT plans in-window chains and the head start together."""
        plan = request(
            Task("read", day(2), 120),
            Task("write", day(4), 180, ("read",)),
            Task("thesis", day(28), 600),
        )
        result = solve_schedule(plan)
        self.assertIn(result.status, PLANNED)
        self.assertEqual(len(blocks_of(result.sessions, "thesis")), 10)
        self.assertEqual(validate_schedule(plan, result.sessions), ())

    def test_replan_never_keeps_a_head_start_over_new_deadline_work(self) -> None:
        """New work due this morning takes the head start's daytime blocks.

        Retaining the earlier 07:00 head start would push the quiz to night.
        """
        plan = request(Task("thesis", day(28), 600))
        first = solve_schedule(plan)
        self.assertEqual(blocks_of(first.sessions, "thesis")[0].start, day(0, 7))
        later = request(Task("thesis", day(28), 600), Task("quiz", day(0, 8), 60))
        outcome = replan_schedule(later, previous_sessions=first.sessions)
        sessions = outcome.schedule.sessions
        self.assertIn(outcome.schedule.status, PLANNED)
        self.assertEqual(
            [session.start for session in blocks_of(sessions, "quiz")],
            [day(0, 7), day(0, 7) + BLOCK],
        )
        self.assertEqual(len(blocks_of(sessions, "thesis")), 10)

    def test_unchanged_replan_keeps_the_head_start(self) -> None:
        """Placed afresh by the same costs, an unchanged head start stays put."""
        plan = request(Task("quiz", day(3), 120), Task("thesis", day(28), 600))
        first = solve_schedule(plan)
        outcome = replan_schedule(plan, previous_sessions=first.sessions)
        self.assertEqual(outcome.schedule.sessions, first.sessions)


Item = TypeVar("Item")


class Picks:
    """A fixed, repeatable stream of choices from a linear congruential step.

    Fixtures only need varied inputs that reproduce exactly, not secrecy.
    """

    def __init__(self, seed: int) -> None:
        """Start the stream from ``seed``."""
        self.state = seed

    def between(self, low: int, high: int) -> int:
        """Return the next integer in ``[low, high)``."""
        self.state = (self.state * 6364136223846793005 + 1442695040888963407) % (
            1 << 64
        )
        return low + (self.state >> 33) % (high - low)

    def choice(self, items: Sequence[Item]) -> Item:
        """Return the next item from ``items``."""
        return items[self.between(0, len(items))]


class RandomizedTests(unittest.TestCase):
    """Head starts never change what deadline work gets, across many requests."""

    def test_invariants_on_random_requests(self) -> None:
        """Same feasibility and shortfall; no night or over-six-hour head start."""
        rng = Picks(20261204)
        zones = ("UTC", "America/New_York", "Asia/Kathmandu", "Europe/Berlin")
        for number in range(40):
            zone = zones[number % len(zones)]
            first = date(2026, 10, 19) + timedelta(days=number % 9)
            local = ZoneInfo(zone)
            start = datetime.combine(first, datetime.min.time(), local)
            tasks = [
                Task(
                    f"due-{index}",
                    start + timedelta(hours=rng.between(10, 14 * 24)),
                    30 * rng.between(1, 24),
                    importance=rng.choice(tuple(Importance)),
                )
                for index in range(rng.between(1, 6))
            ] + [
                Task(
                    f"later-{index}",
                    start + timedelta(days=rng.between(15, 60)),
                    30 * rng.between(1, 120),
                    importance=rng.choice(tuple(Importance)),
                )
                for index in range(rng.between(1, 4))
            ]
            plan = ScheduleRequest(
                first,
                zone,
                start.astimezone(UTC),
                tuple(tasks),
                daily_max_minutes=rng.choice((None, 120, 240, 480)),
            )
            alone = replace(
                plan,
                tasks=tuple(t for t in tasks if t.id not in plan.head_start_targets()),
            )
            with self.subTest(case=number, zone=zone):
                self.assert_invariants(plan, alone)

    def assert_invariants(self, plan: ScheduleRequest, alone: ScheduleRequest) -> None:
        """Compare one request with and without its paced tasks."""
        result = solve_schedule(plan)
        baseline = solve_schedule(alone)
        self.assertEqual(
            result.status is SolveStatus.INFEASIBLE,
            baseline.status is SolveStatus.INFEASIBLE,
        )
        if result.status is SolveStatus.INFEASIBLE:
            result = solve_schedule(plan, triage=True)
            baseline = solve_schedule(alone, triage=True)
            self.assertEqual(
                weighted_shortfall(plan, result.sessions),
                weighted_shortfall(alone, baseline.sessions),
            )
        triage = result.status is SolveStatus.TRIAGE
        self.assertEqual(validate_schedule(plan, result.sessions, partial=triage), ())
        zone = ZoneInfo(plan.timezone)
        paced = plan.head_start_targets()
        load = Counter(s.start.astimezone(zone).date() for s in result.sessions)
        for session in result.sessions:
            if session.task_id in paced:
                self.assertFalse(is_night(session.start, plan.timezone))
                self.assertLessEqual(load[session.start.astimezone(zone).date()], 12)


class ValidatorTests(unittest.TestCase):
    """The target is a soft goal: fewer blocks are valid, more are not."""

    plan = request(Task("essay", day(21), 60))

    def block(self, hour: int) -> Session:
        """Return a head-start block at ``hour`` on the first day."""
        return Session("essay", day(0, hour), day(0, hour) + BLOCK)

    def test_fewer_blocks_than_the_target_are_valid(self) -> None:
        """A complete plan may leave a head start short or empty."""
        self.assertEqual(validate_schedule(self.plan, ()), ())
        self.assertEqual(validate_schedule(self.plan, (self.block(9),)), ())
        self.assertEqual(task_shortfalls(self.plan, ()), ())

    def test_more_blocks_than_the_target_are_invalid(self) -> None:
        """The head start may not exceed its fair share."""
        plan = request(Task("essay", day(42), 60))
        sessions = (self.block(9), self.block(10))
        self.assertEqual(
            [issue.code for issue in validate_schedule(plan, sessions)],
            [ViolationCode.EFFORT],
        )

    def test_progress_reports_planned_against_target(self) -> None:
        """The soft goal is reported, not enforced."""
        progress = head_start_progress(self.plan, (self.block(9),))
        self.assertEqual(len(progress), 1)
        item = progress[0]
        self.assertEqual(
            (item.task_id, item.remaining_minutes, item.target_minutes),
            ("essay", 60, 60),
        )
        self.assertEqual((item.planned_minutes, item.missing_blocks), (30, 1))


class ExplanationTests(unittest.TestCase):
    """Each head start is explained in plain words with its due date."""

    def test_full_short_and_missing_head_starts(self) -> None:
        """Say what was planned and, when short, why."""
        plan = request(
            Task("thesis", day(28), 2400),
            Task("essay", day(21), 60),
            Task("reading", day(42), 600),
        )
        sessions = (
            *(
                Session("thesis", day(1, 9) + i * BLOCK, day(1, 9) + (i + 1) * BLOCK)
                for i in range(40)
            ),
            Session("essay", day(0, 9), day(0, 9) + BLOCK),
        )
        lines = explain_head_starts(
            plan, sessions, {"thesis": "Thesis", "essay": "Essay"}
        )
        self.assertEqual(
            lines,
            [
                "A head start on Thesis, due Mon, Jan 4: 20 hours of its 40 hours "
                "in these two weeks, its fair share of the time until then.",
                "A head start on Essay, due Mon, Dec 28: 30 minutes of its 1 hour "
                "in these two weeks. A fair share is 1 hour, but the rest doesn't "
                "fit in the free daytime left, since head starts come after "
                "work due sooner and keep days to six hours.",
                "No head start on an assignment, due Mon, Jan 18, yet: no free "
                "daytime is left, since head starts come after work due "
                "sooner and keep days to six hours.",
            ],
        )


if __name__ == "__main__":
    unittest.main()
