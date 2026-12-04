"""The staged evaluation split: stage chains planned through the adapter."""

import unittest
from dataclasses import replace
from datetime import timedelta

from evaluation.scheduling.run import (
    EVALUATION_DETERMINISTIC_LIMIT,
    EVALUATION_WALL_LIMIT_SECONDS,
)
from evaluation.scheduling.staged import (
    Step,
    adapt,
    order_kept,
    run_staged,
    staged_cases,
    staged_summary,
)
from scheduling.models import Session


class StagedEvaluationTests(unittest.TestCase):
    """Every staged case passes, and the checks can fail."""

    def test_every_case_passes(self) -> None:
        """Plans keep stage order, validate, and hold back the right stages."""
        rows = run_staged(
            staged_cases(),
            time_limit_seconds=EVALUATION_WALL_LIMIT_SECONDS,
            deterministic_limit=EVALUATION_DETERMINISTIC_LIMIT,
        )
        failed = [row.case_id for row in rows if not row.passed]
        self.assertEqual(failed, [])
        summary = staged_summary(rows)
        self.assertEqual(summary["cases"], len(staged_cases()))
        self.assertGreater(summary["head_start_blocks"], 0)
        self.assertIn("does_not_fit", {row.oracle for row in rows})

    def test_order_check_catches_a_dependent_that_starts_early(self) -> None:
        """The split's own order check is independent of the validator."""
        case = staged_cases()[0]
        request = adapt(case).request
        topic, outline = request.tasks[0], request.tasks[1]
        start = request.window_start
        early = (
            Session(outline.id, start, start + timedelta(minutes=30)),
            Session(
                topic.id,
                start + timedelta(minutes=30),
                start + timedelta(minutes=60),
            ),
        )
        self.assertFalse(order_kept(request, early))

    def test_cases_are_built_from_saved_links(self) -> None:
        """Links reach the request as prerequisite ids."""
        case = replace(
            staged_cases()[0],
            steps=(
                Step("a", staged_cases()[0].steps[0].due, 30),
                Step("b", staged_cases()[0].steps[0].due, 30, ("a",)),
            ),
        )
        self.assertEqual(adapt(case).request.tasks[1].prerequisite_ids, ("a",))
