"""The exam evaluation split: spaced review that never harms deadline work."""

import unittest

from evaluation.scheduling.exam import (
    assess_exam,
    exam_cases,
    exam_summary,
    run_exam,
)
from evaluation.scheduling.run import (
    EVALUATION_DETERMINISTIC_LIMIT,
    EVALUATION_WALL_LIMIT_SECONDS,
)
from scheduling.solver import SolveResult, SolveStatus


class ExamEvaluationTests(unittest.TestCase):
    """Every exam case passes, and the split's own checks can fail."""

    def test_every_case_passes_and_spacing_helps(self) -> None:
        """Every case passes and spacing lowers the largest daily share."""
        rows = run_exam(
            exam_cases(),
            time_limit_seconds=EVALUATION_WALL_LIMIT_SECONDS,
            deterministic_limit=EVALUATION_DETERMINISTIC_LIMIT,
        )
        self.assertEqual([row.case_id for row in rows if not row.passed], [])
        summary = exam_summary(rows)
        self.assertEqual(summary["deadline_preserved"], len(exam_cases()))
        self.assertLess(
            summary["mean_max_day_share"], summary["plain_mean_max_day_share"]
        )
        self.assertGreater(
            summary["mean_review_days"], summary["plain_mean_review_days"]
        )

    def test_a_plan_without_sessions_fails(self) -> None:
        """An unresolved plan is neither valid nor harmless."""
        case = exam_cases()[0]
        empty = SolveResult(SolveStatus.UNRESOLVED, "UNKNOWN")
        planned = SolveResult(SolveStatus.FEASIBLE, "OPTIMAL")
        row = assess_exam(case, empty, planned)
        self.assertFalse(row.valid)
        self.assertFalse(row.deadline_preserved)
        self.assertFalse(row.passed)

    def test_two_unresolved_solves_preserve_nothing(self) -> None:
        """Matching outcomes count only when they are plans."""
        case = exam_cases()[0]
        empty = SolveResult(SolveStatus.UNRESOLVED, "UNKNOWN")
        row = assess_exam(case, empty, empty)
        self.assertFalse(row.deadline_preserved)
        self.assertFalse(row.passed)


if __name__ == "__main__":
    unittest.main()
