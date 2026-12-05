"""Exam prep: an exam's study time is spread over several days before it.

Spacing is a soft cost (``scheduling.spacing``): an exam's review goes on
three or more days with no day above 40% of it and a light last day, when
time allows. It never changes which plans are valid, never harms deadline
work (feasibility, triage shortfall, night and rest time), always yields to
rest rules and daily limits, composes with head starts, prerequisites and
the contiguity pass, and the validator never rejects a plan for it.
"""

import unittest
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import patch

from scheduling import solver
from scheduling.explain import explain_spacing
from scheduling.models import (
    BLOCK,
    BusyInterval,
    Importance,
    RestRules,
    ScheduleRequest,
    Session,
    Task,
    TaskKind,
)
from scheduling.solver import SolveResult, SolveStatus, is_night, solve_schedule
from scheduling.spacing import (
    EVEN_COST,
    OFF_PATTERN_COST,
    OVER_CAP_COST,
    SPACING_SPAN,
    DayRule,
    SpacingPlan,
    exam_spacing,
    plan_spacing,
)
from scheduling.validation import validate_schedule, weighted_shortfall

START = date(2026, 12, 7)  # A Monday.
WINDOW_START = datetime(2026, 12, 7, tzinfo=UTC)
PLANNED = (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL)
EXAM = TaskKind.EXAM


def at(offset: int, hour: int = 0) -> datetime:
    """Return ``hour`` o'clock UTC on the window's ``offset``-th day."""
    return WINDOW_START + timedelta(days=offset, hours=hour)


def request(
    *tasks: Task,
    busy: tuple[BusyInterval, ...] = (),
    rest: RestRules | None = None,
    daily_max_minutes: int | None = None,
) -> ScheduleRequest:
    """Build a UTC request for the fixture window."""
    return ScheduleRequest(
        START,
        "UTC",
        WINDOW_START,
        tasks,
        busy=busy,
        daily_max_minutes=daily_max_minutes,
        rest=rest or RestRules(),
    )


def solve(value: ScheduleRequest, *, triage: bool = False) -> SolveResult:
    """Solve deterministically, as the evaluation does."""
    return solve_schedule(
        value, time_limit_seconds=10, deterministic_time_limit=5, triage=triage
    )


def pattern(blocks: int, days: int, *, light_last: bool = True) -> SpacingPlan:
    """Return the review pattern for ``blocks`` over ``days`` free days."""
    plan = plan_spacing(blocks, range(days), light_last=light_last)
    if plan is None:
        raise AssertionError("Expected a review pattern.")
    return plan


def per_day(sessions: Sequence[Session], task_id: str) -> Counter[int]:
    """Count one task's 30-minute blocks on each window day."""
    counts: Counter[int] = Counter()
    for session in sessions:
        if session.task_id == task_id:
            blocks = (session.end - session.start) // BLOCK
            counts[(session.start - WINDOW_START).days] += blocks
    return counts


def nights(sessions: Sequence[Session]) -> int:
    """Count planned blocks at night."""
    return sum(
        (session.end - session.start) // BLOCK
        for session in sessions
        if is_night(session.start, "UTC")
    )


def as_assignment(value: ScheduleRequest) -> ScheduleRequest:
    """Return the same request with every exam marked as ordinary work."""
    return replace(
        value,
        tasks=tuple(replace(task, kind=TaskKind.ASSIGNMENT) for task in value.tasks),
    )


class PatternTests(unittest.TestCase):
    """The review pattern is plain arithmetic on blocks and free days."""

    def test_twelve_blocks_over_a_week_use_three_evenly_spread_days(self) -> None:
        """Six hours over seven days: Mon, Thu and a light last day."""
        plan = pattern(12, 7)
        self.assertEqual(plan.review_days, (0, 3, 6))
        self.assertEqual(plan.light_day, 6)
        self.assertEqual((plan.day_cap, plan.light_cap, plan.even), (5, 2, 4))

    def test_long_review_gets_one_more_day_per_two_hours(self) -> None:
        """Twelve hours of review use six days, first and last included."""
        plan = pattern(24, 10)
        self.assertEqual(len(plan.review_days), 6)
        self.assertEqual(plan.review_days[0], 0)
        self.assertEqual(plan.review_days[-1], 9)

    def test_short_review_never_uses_more_days_than_blocks(self) -> None:
        """One block goes on the last free day; two go on the first and last."""
        one = pattern(1, 5)
        self.assertEqual(one.review_days, (4,))
        self.assertIsNone(one.light_day)
        self.assertEqual(pattern(2, 5).review_days, (0, 4))

    def test_head_start_exam_has_no_light_day(self) -> None:
        """An exam after the window has no last day inside it."""
        self.assertIsNone(pattern(6, 14, light_last=False).light_day)

    def test_nothing_to_plan(self) -> None:
        """No blocks or no free day means no pattern."""
        self.assertIsNone(plan_spacing(0, range(3), light_last=True))
        self.assertIsNone(plan_spacing(4, (), light_last=True))

    def test_day_rules_are_convex(self) -> None:
        """Each further block costs at least as much; segments match costs."""
        plan = pattern(12, 7)
        for day in range(7):
            rule = plan.rule(day)
            marginals = [rule.cost(c + 1) - rule.cost(c) for c in range(12)]
            self.assertEqual(marginals, sorted(marginals))
            runs = list(rule.segments(12))
            self.assertEqual(sum(capacity for capacity, _ in runs), 12)
            self.assertEqual(
                [cost for capacity, cost in runs for _ in range(capacity)],
                marginals,
            )
        self.assertEqual(plan.rule(1), DayRule(OFF_PATTERN_COST, ((5, OVER_CAP_COST),)))

    def test_spacing_stays_inside_the_waiting_tier(self) -> None:
        """The solver's layering relies on these bounds (see its docstring)."""
        self.assertLess(SPACING_SPAN, solver._WAIT_SPAN)
        self.assertGreater(EVEN_COST, 24)
        self.assertGreater(OFF_PATTERN_COST - EVEN_COST, 24)
        self.assertGreater(OVER_CAP_COST - OFF_PATTERN_COST, 24)

    def test_tiers_without_exams_are_the_module_constants(self) -> None:
        """Requests without exams keep every tier cost exactly as before."""
        tiers = solver._tiers(request(Task("essay", at(6, 9), 360)))
        self.assertEqual(
            (tiers.tier, tiers.night, tiers.head_start, tiers.rest),
            (
                solver._TIER_COST,
                solver._NIGHT_COST,
                solver._HEAD_START_COST,
                solver._REST_COST,
            ),
        )
        two = solver._tiers(
            request(
                Task("quiz", at(3, 9), 60, kind=EXAM),
                Task("midterm", at(6, 9), 360, kind=EXAM),
            )
        )
        self.assertEqual(two.span, solver._WAIT_SPAN + 2 * solver._EXAM_PAD)


class SpacingTests(unittest.TestCase):
    """An exam alone is spread over the days before it."""

    def test_exam_is_spread_with_a_light_last_day(self) -> None:
        """Three or more days, none above its share, a short last day."""
        exam = Task("midterm", at(6, 9), 360, kind=EXAM)
        result = solve(request(exam))
        self.assertIn(result.status, PLANNED)
        self.assertEqual(validate_schedule(request(exam), result.sessions), ())
        counts = per_day(result.sessions, "midterm")
        self.assertEqual(sum(counts.values()), 12)
        self.assertGreaterEqual(len(counts), 3)
        self.assertLessEqual(max(counts.values()), 5)
        self.assertLessEqual(counts[max(counts)], 2)
        self.assertEqual(nights(result.sessions), 0)
        (report,) = exam_spacing(request(exam), result.sessions)
        self.assertTrue(report.spread)
        self.assertLessEqual(report.max_day_share, 0.42)

    def test_the_same_work_as_an_assignment_is_done_early(self) -> None:
        """Ordinary work is still planned as early as the load allows."""
        work = Task("essay", at(6, 9), 360)
        counts = per_day(solve(request(work)).sessions, "essay")
        self.assertLessEqual(len(counts), 2)

    def test_flow_cost_matches_the_objective(self) -> None:
        """The flow's per-day exam arcs price spacing exactly as value() does."""
        exams = request(
            Task("midterm", at(6, 9), 360, kind=EXAM),
            Task("quiz", at(3, 12), 90, kind=EXAM),
            Task("essay", at(4, 17), 300),
        )
        slots = solver._slots(exams)
        objective = solver._Objective.build(exams, slots, ())
        found = solver._flow_assignment(exams, slots, objective)
        if found is None:
            self.fail("The flow found no plan.")
        assignment, bound = found
        self.assertEqual(objective.value(assignment), bound)

    def test_validator_never_rejects_massed_review(self) -> None:
        """Massed review is valid; the advisory metric flags it as not spread."""
        exam = Task("midterm", at(6, 9), 120, kind=EXAM)
        massed = tuple(
            Session("midterm", at(0, 9) + step * BLOCK, at(0, 9) + (step + 1) * BLOCK)
            for step in range(4)
        )
        self.assertEqual(validate_schedule(request(exam), massed), ())
        (report,) = exam_spacing(request(exam), massed)
        self.assertFalse(report.spread)
        self.assertEqual(report.max_day_share, 1.0)


class NoHarmTests(unittest.TestCase):
    """Deadline work keeps everything that matters when an exam is spaced."""

    def assert_no_harm(self, value: ScheduleRequest, *, triage: bool = False) -> None:
        """Compare the plan with the same request without exams."""
        spaced = solve(value, triage=triage)
        plain = solve(as_assignment(value), triage=triage)
        self.assertEqual(spaced.status, plain.status)
        self.assertEqual(
            weighted_shortfall(value, spaced.sessions),
            weighted_shortfall(value, plain.sessions),
        )
        self.assertLessEqual(nights(spaced.sessions), nights(plain.sessions))
        if spaced.sessions:
            partial = spaced.status is SolveStatus.TRIAGE
            self.assertEqual(
                validate_schedule(value, spaced.sessions, partial=partial), ()
            )
        for task in value.tasks:
            if task.kind is TaskKind.ASSIGNMENT and spaced.status in PLANNED:
                planned = sum(per_day(spaced.sessions, task.id).values())
                self.assertEqual(planned, task.required_blocks)

    def test_deadline_work_due_sooner_is_untouched(self) -> None:
        """Assignments due before the exam are all planned, in daytime."""
        self.assert_no_harm(
            request(
                Task("essay", at(2, 17), 600),
                Task("lab", at(4, 12), 240),
                Task("midterm", at(6, 9), 480, kind=EXAM),
            )
        )

    def test_tight_window_keeps_deadline_work_off_nights(self) -> None:
        """Spacing never pushes anything into the night to spread the exam."""
        busy = tuple(
            BusyInterval(at(offset, 7), at(offset, 17)) for offset in range(14)
        )
        self.assert_no_harm(
            request(
                Task("essay", at(3, 23), 720),
                Task("midterm", at(4, 9), 600, kind=EXAM),
                busy=busy,
            )
        )

    def test_triage_shortfall_is_unchanged(self) -> None:
        """When work cannot all fit, the weighted shortfall is the same."""
        busy = tuple(
            BusyInterval(at(offset, 9), at(offset, 21)) for offset in range(14)
        )
        value = request(
            Task("essay", at(1, 23), 900, importance=Importance.HIGH),
            Task("midterm", at(2, 9), 900, kind=EXAM),
            Task("reading", at(2, 9), 300, importance=Importance.LOW),
            busy=busy,
            daily_max_minutes=360,
        )
        self.assertEqual(solve(value, triage=True).status, SolveStatus.TRIAGE)
        self.assert_no_harm(value, triage=True)

    def test_spacing_never_makes_deadline_days_heavier(self) -> None:
        """An exchange through several tasks cannot buy spacing with load.

        Free time is 9:00-17:00 on four days only. Without the grown tiers,
        spreading the exam while another task moved earlier outweighed a
        load tier and put eight hours of deadline work on the first day.
        """
        free = {0, 7, 8, 10}
        busy = tuple(
            BusyInterval(at(offset, start), at(offset, end))
            for offset in range(14)
            for start, end in (((0, 9), (17, 24)) if offset in free else ((0, 24),))
        )
        value = request(
            Task("t0", at(13), 630, kind=EXAM),
            Task("t1", at(9), 150),
            Task("t2", at(8), 150),
            Task("t3", at(8), 510),
            busy=busy,
        )
        self.assert_no_harm(value)
        tiers = solver._Tiers()

        def load(result: SolveResult) -> int:
            days: Counter[int] = Counter()
            for task in value.tasks:
                days.update(per_day(result.sessions, task.id))
            return sum(tiers.load_cost(count) for count in days.values())

        self.assertLessEqual(load(solve(value)), load(solve(as_assignment(value))))

    def test_infeasible_stays_infeasible(self) -> None:
        """Spacing never makes an impossible exam look possible."""
        exam = Task("midterm", at(0, 12), 1200, kind=EXAM)
        self.assertEqual(solve(request(exam)).status, SolveStatus.INFEASIBLE)


class RulesWinTests(unittest.TestCase):
    """Rest rules and daily limits are hard; spacing only works around them."""

    def test_days_off_and_daily_limit_hold(self) -> None:
        """Tuesday and Thursday off and two hours a day are kept."""
        value = request(
            Task("midterm", at(6, 9), 480, kind=EXAM),
            rest=RestRules(days_off=(1, 3), no_study_after=time(21)),
            daily_max_minutes=120,
        )
        result = solve(value)
        self.assertIn(result.status, PLANNED)
        self.assertEqual(validate_schedule(value, result.sessions), ())
        counts = per_day(result.sessions, "midterm")
        self.assertNotIn(1, counts)
        self.assertNotIn(3, counts)
        self.assertLessEqual(max(counts.values()), 4)

    def test_only_two_free_days_split_review_across_them(self) -> None:
        """With two free days, review uses both and says so calmly."""
        busy = tuple(
            BusyInterval(at(offset, 0), at(offset + 1, 0)) for offset in range(1, 5)
        )
        exam = Task("midterm", at(5, 12), 360, kind=EXAM)
        value = request(exam, busy=busy)
        result = solve(value)
        self.assertIn(result.status, PLANNED)
        counts = per_day(result.sessions, "midterm")
        self.assertEqual(set(counts), {0, 5})
        plain = solve(as_assignment(value))
        self.assertEqual(nights(result.sessions), nights(plain.sessions))
        (line,) = explain_spacing(value, result.sessions, {"midterm": "Midterm"})
        self.assertEqual(
            line,
            "Only 2 days were free before Midterm, so review is split across those.",
        )


class CompositionTests(unittest.TestCase):
    """Head starts, prerequisites and contiguity keep working with exams."""

    def test_head_start_exam_is_spread_and_as_large(self) -> None:
        """An exam after the window gets the same head start, spread out."""
        final = Task("final", at(27, 9), 1200, kind=EXAM)
        spaced = solve(request(final))
        plain = solve(request(replace(final, kind=TaskKind.ASSIGNMENT)))
        counts = per_day(spaced.sessions, "final")
        self.assertEqual(
            sum(counts.values()), sum(per_day(plain.sessions, "final").values())
        )
        self.assertGreaterEqual(len(counts), 3)
        self.assertLessEqual(max(counts.values()), 12)
        self.assertEqual(nights(spaced.sessions), 0)
        self.assertEqual(validate_schedule(request(final), spaced.sessions), ())

    def test_exam_after_a_prerequisite_keeps_the_order(self) -> None:
        """A staged step before the exam still comes first."""
        notes = Task("notes", at(5, 17), 180)
        exam = Task("midterm", at(6, 9), 360, ("notes",), kind=EXAM)
        value = request(notes, exam)
        result = solve(value)
        self.assertIn(result.status, PLANNED)
        self.assertEqual(validate_schedule(value, result.sessions), ())
        last_note = max(s.end for s in result.sessions if s.task_id == "notes")
        first_exam = min(s.start for s in result.sessions if s.task_id == "midterm")
        self.assertLessEqual(last_note, first_exam)

    def test_contiguity_keeps_each_days_exam_blocks(self) -> None:
        """Regrouping into runs never merges spaced review into one day."""
        value = request(
            Task("essay", at(5, 17), 480),
            Task("midterm", at(6, 9), 480, kind=EXAM),
            Task("quiz", at(4, 12), 120, kind=EXAM),
        )
        regrouped = solve(value)
        with patch.object(
            solver, "_contiguous", lambda _request, _objective, chosen: chosen
        ):
            as_solved = solve(value)
        for task_id in ("essay", "midterm", "quiz"):
            self.assertEqual(
                per_day(regrouped.sessions, task_id),
                per_day(as_solved.sessions, task_id),
            )
        self.assertGreaterEqual(len(per_day(regrouped.sessions, "midterm")), 3)
        self.assertEqual(validate_schedule(value, regrouped.sessions), ())


class ExplanationTests(unittest.TestCase):
    """Spacing is explained calmly, by weekday."""

    def test_spread_review_names_its_days(self) -> None:
        """Spread review names its weekdays and why it helps."""
        exam = Task("midterm", at(6, 9), 360, kind=EXAM)
        result = solve(request(exam))
        (line,) = explain_spacing(
            request(exam), result.sessions, {"midterm": "Midterm"}
        )
        self.assertEqual(
            line,
            "Midterm review is spread over Mon, Thu, and Sun, a little each day, "
            "which helps it stick.",
        )

    def test_night_only_review_names_its_days(self) -> None:
        """Review in night-only time is not called "only one day was free"."""
        busy = tuple(
            BusyInterval(at(offset, 7), at(offset, 23)) for offset in range(14)
        )
        exam = Task("midterm", at(2, 12), 120, kind=EXAM)
        value = request(exam, busy=busy)
        result = solve(value)
        self.assertIn(result.status, PLANNED)
        (report,) = exam_spacing(value, result.sessions)
        self.assertTrue(report.days)
        lines = explain_spacing(value, result.sessions, {"midterm": "Midterm"})
        self.assertEqual(len(lines), 1)
        self.assertNotIn("free before", lines[0])
        self.assertTrue(lines[0].startswith("Midterm review is "))

    def test_no_exams_no_lines(self) -> None:
        """Plans without exams say nothing about spacing."""
        work = Task("essay", at(6, 9), 360)
        self.assertEqual(
            explain_spacing(request(work), solve(request(work)).sessions, {}), []
        )


if __name__ == "__main__":
    unittest.main()
