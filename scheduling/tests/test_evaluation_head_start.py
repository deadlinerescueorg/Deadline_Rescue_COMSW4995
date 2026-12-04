"""Tests for the head-start evaluation split and its rolling replay."""

import unittest
from datetime import UTC, date, datetime

from evaluation.scheduling.head_start import (
    HeadStartCase,
    assess_head_start,
    fair_share,
    head_start_cases,
    head_start_summary,
    rolling_cases,
    run_head_start,
    run_rolling,
)
from scheduling.models import BLOCK, ScheduleRequest, Session, Task
from scheduling.solver import SolveResult, SolveStatus

LIMITS = {"time_limit_seconds": 120.0, "deterministic_limit": 10.0}
FIRST = date(2026, 12, 7)
START = datetime(2026, 12, 7, tzinfo=UTC)


class HeadStartEvaluationTests(unittest.TestCase):
    """The split's own checks catch bad plans and pass the solver's."""

    def test_fair_share_matches_the_scheduler_rule(self) -> None:
        """The independent recomputation agrees on every case."""
        for case in head_start_cases():
            with self.subTest(case=case.case_id):
                self.assertEqual(
                    fair_share(case.request), case.request.head_start_targets()
                )

    def test_every_case_passes_every_check(self) -> None:
        """Valid plans that keep deadline work, avoid nights and long days."""
        rows = run_head_start(head_start_cases(), **LIMITS)
        rolling = run_rolling(rolling_cases(), **LIMITS)
        summary = head_start_summary(rows, rolling)
        self.assertEqual(summary["valid_plans"], summary["cases"])
        self.assertEqual(summary["in_window_preserved"], summary["cases"])
        self.assertEqual(
            (summary["night_blocks"], summary["over_six_hour_days"]), (0, 0)
        )
        by_case = {row.case_id: row for row in rows}
        self.assertEqual(by_case["full-window"].planned_blocks, 0)
        self.assertEqual(by_case["triage-overload"].status, "triage")

    def test_head_starts_prevent_the_later_crunch(self) -> None:
        """Daily replanning with head starts never runs over or out of time."""
        results = {
            (row.case_id, row.strategy): row
            for row in run_rolling(rolling_cases(), **LIMITS)
        }
        for case in rolling_cases():
            with self.subTest(case=case.case_id):
                paced = results[(case.case_id, "head_start")]
                old = results[(case.case_id, "exclude")]
                self.assertEqual(paced.unfinished_minutes, 0)
                self.assertEqual(paced.mornings_over_capacity, 0)
                self.assertEqual((paced.failed_mornings, old.failed_mornings), (0, 0))
                self.assertLessEqual(paced.peak_day_minutes, old.peak_day_minutes)
        crunch = results[("crunch", "exclude")]
        self.assertGreater(crunch.unfinished_minutes, 0)
        exams = results[("exam-week", "exclude")]
        self.assertGreater(
            exams.peak_day_minutes,
            results[("exam-week", "head_start")].peak_day_minutes,
        )

    def test_a_head_start_past_its_share_is_invalid(self) -> None:
        """Planning more than the fair share fails the split's checks."""
        request = ScheduleRequest(
            FIRST, "UTC", START, (Task("essay", datetime(2027, 1, 18, tzinfo=UTC), 60),)
        )
        nine = START.replace(hour=9)
        sessions = tuple(
            Session("essay", nine + index * BLOCK, nine + (index + 1) * BLOCK)
            for index in range(2)
        )
        case = HeadStartCase("over", request, "Two blocks for a one-block share.")
        result = SolveResult(SolveStatus.FEASIBLE, "OPTIMAL", sessions)
        empty = SolveResult(SolveStatus.FEASIBLE, "OPTIMAL")
        row = assess_head_start(case, result, empty)
        self.assertFalse(row.valid)
        self.assertEqual((row.target_blocks, row.planned_blocks), (1, 2))

    def test_a_night_head_start_is_counted(self) -> None:
        """Night blocks are reported even when they are otherwise valid."""
        request = ScheduleRequest(
            FIRST,
            "UTC",
            START,
            (Task("thesis", datetime(2027, 1, 4, tzinfo=UTC), 600),),
        )
        session = Session("thesis", START, START + BLOCK)
        case = HeadStartCase("night", request, "A midnight head start.")
        row = assess_head_start(
            case,
            SolveResult(SolveStatus.FEASIBLE, "OPTIMAL", (session,)),
            SolveResult(SolveStatus.FEASIBLE, "OPTIMAL"),
        )
        self.assertTrue(row.valid)
        self.assertEqual(row.night_blocks, 1)


if __name__ == "__main__":
    unittest.main()
