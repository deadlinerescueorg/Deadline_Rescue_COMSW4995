"""Tests for the triage split and its exhaustive oracle."""

import unittest
from datetime import UTC, date, datetime
from itertools import product

from evaluation.scheduling.oracle import (
    HALF_HOUR,
    _day_caps,
    _open_slots,
    check,
    triage_optimum,
)
from evaluation.scheduling.triage import (
    assess_triage,
    run_triage,
    triage_cases,
    triage_summary,
)
from scheduling.models import (
    IMPORTANCE_WEIGHTS,
    Importance,
    ScheduleRequest,
    Session,
    Task,
)
from scheduling.validation import validate_schedule, weighted_shortfall

FIRST = datetime(2026, 12, 8, 21, tzinfo=UTC)


def tiny(*tasks: Task, daily_max_minutes: int | None = None) -> ScheduleRequest:
    """Build a request whose window has only six open blocks (21:00-24:00 UTC)."""
    return ScheduleRequest(
        date(2026, 11, 25),
        "UTC",
        FIRST,
        tasks,
        daily_max_minutes=daily_max_minutes,
    )


def at(blocks: int) -> datetime:
    """Return the instant ``blocks`` half hours after the first open block."""
    return FIRST + blocks * HALF_HOUR


def naive_optimum(request: ScheduleRequest) -> int:
    """Try every assignment, keeping those the oracle's checker accepts."""
    slots = _open_slots(request)
    needs = {
        task.id: -(-task.remaining_minutes // 30) * IMPORTANCE_WEIGHTS[task.importance]
        for task in request.tasks
    }
    best = sum(needs.values())
    weights = {task.id: IMPORTANCE_WEIGHTS[task.importance] for task in request.tasks}
    for choice in product([None, *weights], repeat=len(slots)):
        sessions = [
            Session(task_id, start, start + HALF_HOUR)
            for task_id, start in zip(choice, slots, strict=True)
            if task_id is not None
        ]
        if not check(request, sessions, partial=True):
            planned = sum(weights[session.task_id] for session in sessions)
            best = min(best, sum(needs.values()) - planned)
    return best


class TriageOracleTests(unittest.TestCase):
    """The memoized search agrees with plain enumeration and both checkers."""

    def test_matches_plain_enumeration(self) -> None:
        """Deadlines, limits, priorities and prerequisites all agree."""
        high, low = Importance.HIGH, Importance.LOW
        requests = {
            "priorities": tiny(
                Task("a", at(6), 120, importance=low),
                Task("b", at(4), 90, importance=high),
            ),
            "daily limit": tiny(
                Task("a", at(6), 90), Task("b", at(6), 90), daily_max_minutes=90
            ),
            "prerequisite": tiny(
                Task("p", at(6), 120, importance=low),
                Task("d", at(4), 60, ("p",), importance=high),
                Task("x", at(2), 60),
            ),
            "chain": tiny(
                Task("a", at(6), 60),
                Task("b", at(6), 90, ("a",), importance=high),
                Task("c", at(5), 60, ("b",), importance=low),
            ),
        }
        for name, request in requests.items():
            with self.subTest(name):
                optimum, witness = triage_optimum(request)
                self.assertEqual(optimum, naive_optimum(request))
                self.assertEqual(check(request, witness, partial=True), [])
                self.assertEqual(validate_schedule(request, witness, partial=True), ())
                self.assertEqual(weighted_shortfall(request, witness), optimum)

    def test_refuses_requests_too_large_to_search(self) -> None:
        """Exhaustive search is only for small cases."""
        with self.assertRaisesRegex(ValueError, "too large"):
            triage_optimum(tiny(Task("a", at(6), 30)), max_slots=2)


class TriageSplitTests(unittest.TestCase):
    """Every case needs triage and the solver reaches the oracle's optimum."""

    def test_cases_cannot_fit_and_the_solver_matches_the_oracle(self) -> None:
        """All plans are valid, labelled triage and exactly optimal."""
        cases = triage_cases()
        self.assertEqual(len({case.case_id for case in cases}), len(cases))
        rows = run_triage(cases, time_limit_seconds=60.0, deterministic_limit=10.0)
        summary = triage_summary(rows)
        self.assertEqual(summary["valid_triage_plans"], len(cases))
        self.assertEqual(summary["matches_oracle"], len(cases))
        self.assertTrue(all(case.optimum > 0 for case in cases))

    def test_assessment_flags_worse_or_mislabelled_plans(self) -> None:
        """An empty plan is valid but not optimal; a wrong status is invalid."""
        case = triage_cases()[0]
        empty = assess_triage(case, (), "triage")
        self.assertTrue(empty.valid)
        self.assertFalse(empty.matches_oracle)
        _, witness = triage_optimum(case.request)
        mislabelled = assess_triage(case, witness, "feasible")
        self.assertTrue(mislabelled.matches_oracle)
        self.assertFalse(mislabelled.valid)


class OracleDayCapTests(unittest.TestCase):
    """Completed work across local midnight is charged to both local days."""

    def test_completed_session_is_split_at_local_midnight(self) -> None:
        """A 23:45-00:15 session uses 15 minutes of each day's limit."""
        zone = "Asia/Kathmandu"  # UTC+05:45, so blocks straddle midnight.
        midnight = datetime(2026, 11, 25, 18, 15, tzinfo=UTC)  # Nov 26 00:00
        request = ScheduleRequest(
            date(2026, 11, 25),
            zone,
            midnight + HALF_HOUR,
            (Task("a", midnight + 4 * HALF_HOUR, 30),),
            daily_max_minutes=45,
            completed_sessions=(
                Session("done", midnight - HALF_HOUR / 2, midnight + HALF_HOUR / 2),
            ),
        )
        caps = _day_caps(request)
        assert caps is not None
        self.assertEqual(caps[date(2026, 11, 25)], 1)
        self.assertEqual(caps[date(2026, 11, 26)], 1)
