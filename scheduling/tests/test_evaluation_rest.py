"""The rest evaluation split: plans that keep days off, meals and study hours."""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta

from evaluation.scheduling.oracle import in_rest
from evaluation.scheduling.rest import (
    assess_rest,
    rest_cases,
    rest_summary,
    run_rest,
)
from evaluation.scheduling.run import (
    EVALUATION_DETERMINISTIC_LIMIT,
    EVALUATION_WALL_LIMIT_SECONDS,
)
from scheduling.models import RestRules, Session
from scheduling.solver import SolveResult, SolveStatus


class RestEvaluationTests(unittest.TestCase):
    """Every rest case passes, and the split's own checks can fail."""

    def test_every_case_passes(self) -> None:
        """Plans keep rest, validate, and say no only when rest is the reason."""
        rows = run_rest(
            rest_cases(),
            time_limit_seconds=EVALUATION_WALL_LIMIT_SECONDS,
            deterministic_limit=EVALUATION_DETERMINISTIC_LIMIT,
        )
        failed = [row for row in rows if not row.passed]
        self.assertEqual(failed, [])
        summary = rest_summary(rows)
        self.assertEqual(summary["cases"], len(rest_cases()))
        self.assertEqual(summary["rest_minutes_used"], 120)
        self.assertEqual(
            {row.status for row in rows}, {"planned", "infeasible", "triage"}
        )

    def test_oracle_rest_check_reads_the_wall_clock(self) -> None:
        """The oracle's own test catches both 1 AM hours of a fall-back night."""
        (case,) = [c for c in rest_cases() if c.case_id == "dst-fall-back"]
        first = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)  # 1:30 AM EDT
        second = datetime(2026, 11, 1, 6, 30, tzinfo=UTC)  # 1:30 AM EST
        early = datetime(2026, 11, 1, 4, 30, tzinfo=UTC)  # 12:30 AM EDT
        half = timedelta(minutes=30)
        self.assertTrue(in_rest(case.request, first, first + half))
        self.assertTrue(in_rest(case.request, second, second + half))
        self.assertFalse(in_rest(case.request, early, early + half))
        allowed = replace(case.request, rest_allowed_once=True)
        self.assertFalse(in_rest(allowed, second, second + half))

    def test_a_plan_in_rest_time_fails_the_case(self) -> None:
        """A session on the day off fails even if it were otherwise fine."""
        (case,) = [c for c in rest_cases() if c.case_id == "day-off-sunday"]
        # Sunday, Dec 6, 10 AM to 4 PM in New York: six hours, on the day off.
        sunday = datetime.combine(date(2026, 12, 6), time(15), UTC)
        half = timedelta(minutes=30)
        sessions = tuple(
            Session("essay", sunday + i * half, sunday + (i + 1) * half)
            for i in range(12)
        )
        result = SolveResult(SolveStatus.FEASIBLE, "OPTIMAL", sessions)
        row = assess_rest(case, result)
        self.assertEqual(row.rest_minutes_used, 360)
        self.assertFalse(row.rest_kept)
        self.assertFalse(row.valid)
        self.assertFalse(row.passed)
        # The same plan without the rule uses no rest time.
        free = replace(case, request=replace(case.request, rest=RestRules()))
        self.assertTrue(assess_rest(free, result).rest_kept)


if __name__ == "__main__":
    unittest.main()
