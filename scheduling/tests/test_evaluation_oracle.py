"""Tests for the independent oracle and the stress split it labels."""

import unittest
from dataclasses import replace
from datetime import UTC, date, datetime
from unittest.mock import patch

from evaluation.scheduling.cases import (
    _stress_scenario,
    evaluation_cases,
    stress_cases,
)
from evaluation.scheduling.oracle import (
    Label,
    brute_force,
    check,
    flow_schedule,
    label,
    list_schedule,
)
from evaluation.scheduling.run import run_cases, summary
from scheduling.models import BLOCK, ScheduleRequest, Session, Task
from scheduling.validation import validate_schedule

FIRST = datetime(2026, 11, 25, 14, tzinfo=UTC)


def tiny(*tasks: Task, daily_max_minutes: int | None = None) -> ScheduleRequest:
    """Build a request whose window has only six open blocks."""
    return ScheduleRequest(
        date(2026, 11, 25),
        "UTC",
        datetime(2026, 12, 8, 21, tzinfo=UTC),
        tasks,
        daily_max_minutes=daily_max_minutes,
    )


class OracleTests(unittest.TestCase):
    """The oracle agrees with hand labels, brute force and the validator."""

    def test_oracle_reproduces_every_development_and_held_out_label(self) -> None:
        """The independent labels match the hand-built feasibility evidence."""
        for case in evaluation_cases():
            with self.subTest(case=case.case_id):
                self.assertEqual(label(case.request).feasible, case.witness is not None)

    def test_brute_force_agrees_on_tiny_requests(self) -> None:
        """Exhaustive search confirms the flow and tightened-flow verdicts."""
        end = datetime(2026, 12, 9, tzinfo=UTC)
        requests = (
            tiny(Task("a", end, 60), Task("b", end, 90)),
            tiny(Task("a", end, 120), Task("b", end, 90)),
            tiny(Task("a", end - BLOCK * 4, 60), Task("b", end, 60)),
            tiny(Task("a", end, 60), Task("b", end - BLOCK * 4, 30, ("a",))),
            tiny(Task("a", end, 60), Task("b", end, 30, ("a",))),
            tiny(Task("a", end, 90), daily_max_minutes=60),
        )
        for request in requests:
            with self.subTest(request=request.tasks):
                verdict = label(request)
                self.assertIsNotNone(verdict.feasible)
                self.assertEqual(verdict.feasible, brute_force(request))

    def test_brute_force_refuses_large_requests(self) -> None:
        """Enumeration is limited to tiny windows."""
        request = replace(tiny(), now=FIRST)
        with self.assertRaises(ValueError):
            brute_force(request)

    def test_checker_catches_each_kind_of_violation(self) -> None:
        """The oracle's own checker rejects bad blocks, counts and order."""
        end = datetime(2026, 12, 9, tzinfo=UTC)
        request = tiny(
            Task("a", end, 30), Task("b", end, 30, ("a",)), daily_max_minutes=30
        )
        first = request.now
        bad = (
            Session("ghost", first, first + BLOCK),
            Session("b", first, first + BLOCK),
            Session("a", first, first + BLOCK),
            Session("a", first + BLOCK, first + BLOCK * 3),
            Session("b", end, end + BLOCK),
        )
        problems = " ".join(check(request, bad))
        for fragment in (
            "unknown task",
            "double-booked",
            "unavailable block",
            "after its deadline",
            "wrong number",
            "starts before",
            "daily limit",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, problems)

    def test_undetermined_when_neither_proof_applies(self) -> None:
        """A greedy miss with a passing relaxation is reported, not guessed."""
        end = datetime(2026, 12, 9, tzinfo=UTC)
        request = tiny(Task("a", end, 30), Task("b", end, 30, ("a",)))
        self.assertEqual(len(list_schedule(request)), 2)
        with patch("evaluation.scheduling.oracle.list_schedule", return_value=()):
            verdict = label(request)
        self.assertEqual((verdict.feasible, verdict.method), (None, "undetermined"))

    def test_capped_prerequisites_fall_back_to_the_relaxation(self) -> None:
        """Two dependents and a prerequisite cannot share a two-block day."""
        end = datetime(2026, 12, 9, tzinfo=UTC)
        request = tiny(
            Task("a", end, 30),
            Task("b", end, 30, ("a",)),
            Task("c", end, 30, ("a",)),
            daily_max_minutes=60,
        )
        self.assertFalse(brute_force(request))
        self.assertEqual(label(request).method, "tightened_flow")

    def test_scenarios_need_a_feasible_baseline_and_a_verdict(self) -> None:
        """Stress scenario construction rejects unprovable inputs."""
        end = datetime(2026, 12, 9, tzinfo=UTC)
        feasible = tiny(Task("a", end, 30))
        infeasible = tiny(Task("a", end, 600))
        with self.assertRaises(ValueError):
            _stress_scenario("bad", infeasible, feasible, "")
        with (
            patch("evaluation.scheduling.cases.label") as oracle,
            self.assertRaises(ValueError),
        ):
            oracle.side_effect = [label(feasible), Label(None, None, "undetermined")]
            _stress_scenario("bad", feasible, feasible, "")


class StressSplitTests(unittest.TestCase):
    """The stress split has genuinely different structure and sound labels."""

    def test_structure(self) -> None:
        """Twelve open-horizon cases with 25-30 tasks, chains, caps and DST."""
        cases = stress_cases()
        self.assertEqual(len(cases), 12)
        self.assertEqual({case.split for case in cases}, {"stress"})
        self.assertEqual(len({case.case_id for case in cases}), 12)
        for case in cases:
            with self.subTest(case=case.case_id):
                self.assertGreaterEqual(len(case.request.tasks), 25)
                self.assertIsNone(case.request.study_windows)
                self.assertLess(
                    case.request.now - case.request.window_start, BLOCK * 48
                )
        self.assertGreaterEqual(
            sum(any(t.prerequisite_ids for t in c.request.tasks) for c in cases), 3
        )
        self.assertGreaterEqual(
            sum(c.request.daily_max_minutes is not None for c in cases), 5
        )
        dst = [
            case
            for case in cases
            if len({end - start for _, start, end in case.request.local_days()}) > 1
        ]
        self.assertGreaterEqual(len(dst), 4)

    def test_infeasibility_needs_deadline_or_cap_structure(self) -> None:
        """Every infeasible stress case fits in total; structure breaks it."""
        infeasible = [case for case in stress_cases() if case.witness is None]
        self.assertGreaterEqual(len(infeasible), 4)
        for case in infeasible:
            with self.subTest(case=case.case_id):
                request = case.request
                loose = replace(
                    request,
                    tasks=tuple(
                        replace(task, due=request.window_end, prerequisite_ids=())
                        for task in request.tasks
                    ),
                )
                self.assertIsNotNone(flow_schedule(loose, tightened=False))

    def test_witnesses_pass_both_independent_checkers(self) -> None:
        """Oracle witnesses pass the oracle's checker and the app's validator."""
        for case in stress_cases():
            with self.subTest(case=case.case_id):
                self.assertEqual(check(case.original, case.previous), [])
                self.assertEqual(validate_schedule(case.original, case.previous), ())
                if case.witness is not None:
                    self.assertEqual(check(case.request, case.witness), [])
                    self.assertEqual(validate_schedule(case.request, case.witness), ())

    def test_solver_is_correct_on_flow_labelled_stress_cases(self) -> None:
        """Run the prerequisite-free stress cases (the chained ones are slower)."""
        cases = tuple(
            case
            for case in stress_cases()
            if not any(task.prerequisite_ids for task in case.request.tasks)
        )
        totals = summary(run_cases(cases))
        self.assertEqual(totals["correct_status"], len(cases))
        self.assertEqual(totals["false_valid_claims"], 0)

    def test_stress_cases_are_cached(self) -> None:
        """Labels are computed once per process."""
        self.assertIs(stress_cases(), stress_cases())
        self.assertGreater(
            min(
                sum(task.required_blocks for task in case.request.tasks)
                for case in stress_cases()
            ),
            150,
        )
        self.assertTrue(all(case.evidence for case in stress_cases()))


if __name__ == "__main__":
    unittest.main()
