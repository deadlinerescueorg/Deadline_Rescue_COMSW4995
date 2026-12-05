"""Unit tests for the "what if" summary copy."""

import unittest
from datetime import UTC, datetime, timedelta

from scheduling.models import Importance, Session
from scheduling.replan import MovedSession, PlanDiff
from scheduling.solver import SolveStatus
from scheduling.validation import TaskShortfall
from scheduling.whatif import WhatIfFacts, what_if_status, what_if_summary

ZONE = "America/New_York"
LAB = "lab"
QUIZ = "quiz"
TITLES = {LAB: "Lab 4", QUIZ: "Quiz"}


def block(task_id: str, day: int, hour: int, minutes: int = 30) -> Session:
    """A session on a day of November 2026 at a New York hour (EST is UTC-5)."""
    start = datetime(2026, 11, day, hour + 5, tzinfo=UTC)
    return Session(task_id, start, start + timedelta(minutes=minutes))


class WhatIfCopyTests(unittest.TestCase):
    """The student reads these sentences before deciding."""

    def test_status_names_follow_the_solver(self) -> None:
        """Complete plans fit; triage and infeasible keep their names."""
        self.assertEqual(what_if_status(SolveStatus.OPTIMAL), "fits")
        self.assertEqual(what_if_status(SolveStatus.FEASIBLE), "fits")
        self.assertEqual(what_if_status(SolveStatus.TRIAGE), "triage")
        self.assertEqual(what_if_status(SolveStatus.INFEASIBLE), "infeasible")
        self.assertEqual(what_if_status(SolveStatus.SOLVER_ERROR), "unresolved")
        self.assertEqual(what_if_status(SolveStatus.INVALID_PLAN), "unresolved")

    def test_additions_and_a_move_read_as_one_calm_sentence(self) -> None:
        """Added sessions are counted by day; a move names both times."""
        changes = PlanDiff(
            moved=(MovedSession(block(LAB, 27, 15), block(LAB, 28, 10)),),
            added=(
                block(QUIZ, 26, 9, 60),
                block(QUIZ, 26, 14, 30),
            ),
        )
        text = what_if_summary(WhatIfFacts("fits", changes, ZONE, TITLES))
        self.assertEqual(
            text,
            "This would add 2 sessions on Thu and move Lab 4 from Fri 3 PM to "
            "Sat 10 AM. Everything is still on time.",
        )

    def test_back_to_back_blocks_count_as_one_session(self) -> None:
        """Two adjacent half hours are a single session, as on the week grid."""
        first = block(QUIZ, 26, 9)
        second = Session(QUIZ, first.end, first.end + timedelta(minutes=30))
        changes = PlanDiff(added=(first, second))
        text = what_if_summary(WhatIfFacts("fits", changes, ZONE, TITLES))
        self.assertTrue(text.startswith("This would add 1 session on Thu."))

    def test_removals_and_extra_moves_are_counted(self) -> None:
        """Only two moves are named; the rest are counted. Removals are dropped."""
        moves = tuple(
            MovedSession(block(LAB, 26, 9 + n), block(LAB, 27, 9 + n))
            for n in range(0, 8, 2)
        )
        changes = PlanDiff(moved=moves, removed=(block(QUIZ, 30, 9),))
        text = what_if_summary(WhatIfFacts("fits", changes, ZONE, TITLES))
        self.assertIn("move 2 other sessions", text)
        self.assertIn("drop 1 session on Mon", text)

    def test_a_move_to_the_same_weekday_of_another_week_names_the_dates(self) -> None:
        """Fri 3 PM to Fri 3 PM would read as no move, so dates are added."""
        changes = PlanDiff(
            moved=(MovedSession(block(LAB, 27, 15), block(LAB, 29, 15)),)
        )
        same_day = PlanDiff(
            moved=(
                MovedSession(
                    block(LAB, 27, 15),
                    Session(
                        LAB,
                        block(LAB, 27, 15).start + timedelta(days=7),
                        block(LAB, 27, 15).end + timedelta(days=7),
                    ),
                ),
            )
        )
        text = what_if_summary(WhatIfFacts("fits", same_day, ZONE, TITLES))
        self.assertIn("move Lab 4 from Fri, Nov 27, 3 PM to Fri, Dec 4, 3 PM", text)
        plain = what_if_summary(WhatIfFacts("fits", changes, ZONE, TITLES))
        self.assertIn("from Fri 3 PM to Sun 3 PM", plain)

    def test_work_left_out_of_the_window_is_named(self) -> None:
        """Unfinished work due before the window is not claimed to be on time."""
        one = WhatIfFacts("fits", PlanDiff(), ZONE, TITLES, excluded=(LAB,))
        self.assertEqual(
            what_if_summary(one),
            "This would not change your plan. Everything in this plan is still "
            "on time. Lab 4 is due before your planning window starts, so it is "
            "not in this plan.",
        )
        two = WhatIfFacts("fits", PlanDiff(), ZONE, TITLES, excluded=(LAB, QUIZ))
        self.assertIn(
            "Lab 4 and Quiz are due before your planning window starts, so they "
            "are not in this plan.",
            what_if_summary(two),
        )

    def test_nothing_changing_is_said_plainly(self) -> None:
        """An empty diff is "no change", not silence."""
        text = what_if_summary(WhatIfFacts("fits", PlanDiff(), ZONE, TITLES))
        self.assertEqual(
            text, "This would not change your plan. Everything is still on time."
        )

    def test_triage_says_what_would_give_without_softening_it(self) -> None:
        """Skipped and partly planned work is named with real durations."""
        short = (
            TaskShortfall(QUIZ, Importance.LOW, 90, 0, 3),
            TaskShortfall(LAB, Importance.HIGH, 120, 60, 2),
        )
        facts = WhatIfFacts("triage", PlanDiff(), ZONE, TITLES, shortfalls=short)
        text = what_if_summary(facts)
        self.assertIn(
            "Something would have to give: Quiz would be skipped and Lab 4 "
            "would get 1 hour of its 2 hours.",
            text,
        )
        self.assertNotIn("on time", text)

    def test_a_plan_that_was_already_short_is_not_still_on_time(self) -> None:
        """If the approved plan left work out, "still on time" would be untrue."""
        facts = WhatIfFacts("fits", PlanDiff(), ZONE, TITLES, baseline_was_short=True)
        self.assertTrue(what_if_summary(facts).endswith("Everything would fit."))

    def test_no_plan_is_said_honestly(self) -> None:
        """Infeasible and unresolved never imply a plan exists."""
        infeasible = what_if_summary(WhatIfFacts("infeasible", None, ZONE, TITLES))
        self.assertIn("would not all fit", infeasible)
        unresolved = what_if_summary(WhatIfFacts("unresolved", None, ZONE, TITLES))
        self.assertIn("so I can't say", unresolved)
        for text in (infeasible, unresolved):
            self.assertIn("Nothing has been changed", text)
