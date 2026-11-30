"""Check scenario splits and ground truth without invoking the solver."""

import unittest

from scheduling.evaluation_cases import evaluation_cases
from scheduling.models import BLOCK, BLOCK_MINUTES
from scheduling.validation import validate_schedule


class EvaluationCasesTests(unittest.TestCase):
    """Verify the fixed corpus and its independent feasibility evidence."""

    def test_split_and_range(self) -> None:
        """Reserve four cases per scenario family for the held-out run."""
        cases = evaluation_cases()
        self.assertEqual(len(cases), 60)
        self.assertEqual(len({case.case_id for case in cases}), 60)
        for split, count in (("development", 20), ("held_out", 40)):
            group = [case for case in cases if case.split == split]
            self.assertEqual(len(group), count)
            self.assertEqual(len({case.family for case in group}), 10)
        self.assertEqual(max(len(case.request.tasks) for case in cases), 30)

    def test_all_baselines_and_feasibility_witnesses_validate(self) -> None:
        """Check each handcrafted plan against the hard rules."""
        for case in evaluation_cases():
            with self.subTest(case=case.case_id):
                self.assertEqual(validate_schedule(case.original, case.previous), ())
                if case.witness is not None:
                    self.assertEqual(validate_schedule(case.request, case.witness), ())

    def test_infeasible_labels_have_independent_capacity_bounds(self) -> None:
        """Verify a hard upper bound for every infeasible label."""
        for case in evaluation_cases():
            if case.witness is not None:
                continue
            with self.subTest(case=case.case_id):
                request = case.request
                assert request.study_windows is not None
                self.assertEqual(len(request.study_windows), 1)
                window = request.study_windows[0]
                if case.family == "dependency":
                    dependent = next(
                        task for task in request.tasks if task.prerequisite_ids
                    )
                    self.assertEqual(set(dependent.prerequisite_ids), {"prep"})
                    cutoff = dependent.due
                else:
                    cutoff = max(task.due for task in request.tasks)
                capacity = (
                    min(cutoff, window.end) - max(request.now, window.start)
                ) // BLOCK
                if request.daily_max_minutes is not None:
                    capacity = min(capacity, request.daily_max_minutes // BLOCK_MINUTES)
                self.assertGreater(
                    sum(task.required_blocks for task in request.tasks), capacity
                )
                self.assertTrue(case.evidence)
