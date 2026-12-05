"""Rest protection: days off, protected meal times and study-hour bounds.

Rest rules are hard constraints the student sets in Settings. The solver
never plans a block in rest time (on the flow and the CP-SAT path alike), the
independent validator rejects a plan that does, and the explanations name
the rule. "Allow this once" (``rest_allowed_once``) turns the rules into a
strong preference for one plan, so rest time is only used where the work
cannot go anywhere else. All rules read local wall-clock time in the plan's
time zone, so they hold across daylight-saving changes.
"""

import unittest
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time
from unittest.mock import patch
from zoneinfo import ZoneInfo

from scheduling import solver
from scheduling.checkins import session_blocks
from scheduling.explain import (
    explain_changes,
    explain_infeasible,
    explain_rest,
    explain_triage,
    rest_conflict,
)
from scheduling.models import (
    BLOCK,
    MealWindow,
    RestRule,
    RestRules,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.replan import MovedSession, PlanDiff, replan_schedule
from scheduling.solver import SolveResult, SolveStatus, solve_schedule
from scheduling.validation import ViolationCode, validate_schedule

ZONE = "America/New_York"
NEW_YORK = ZoneInfo(ZONE)
SATURDAY = 5  # date.weekday()
SUNDAY = 6
TITLES = {"essay": "Essay", "lab": "Lab report", "thesis": "Thesis"}


def local(day: int, hour: int, minute: int = 0, month: int = 12) -> datetime:
    """Return a New York wall-clock time in 2026 as a UTC instant."""
    return datetime.combine(
        date(2026, month, day), time(hour, minute), NEW_YORK
    ).astimezone(UTC)


def weekend(minutes: int = 360, rest: RestRules | None = None) -> ScheduleRequest:
    """An essay due Monday Dec 7, 5 PM, planned from Saturday 9 AM, 4 h a day.

    Without rest rules Saturday, Sunday and Monday give 12 hours. With
    Sunday off only Saturday's and Monday's 8 hours remain.
    """
    return ScheduleRequest(
        start_date=date(2026, 12, 5),
        timezone=ZONE,
        now=local(5, 9),
        tasks=(Task("essay", local(7, 17), minutes),),
        daily_max_minutes=240,
        rest=rest or RestRules(days_off=(SUNDAY,)),
    )


def local_days(sessions: Sequence[Session]) -> Counter[date]:
    """Count planned minutes per local date."""
    days: Counter[date] = Counter()
    for session in sessions:
        days[session.start.astimezone(NEW_YORK).date()] += 30
    return days


def walls(sessions: Sequence[Session]) -> list[tuple[time, time]]:
    """Return each session's local start and end wall-clock times."""
    return [
        (s.start.astimezone(NEW_YORK).time(), s.end.astimezone(NEW_YORK).time())
        for s in sessions
    ]


class RestRulesModelTests(unittest.TestCase):
    """The rules validate themselves and name what they protect."""

    def test_rejects_rules_that_leave_nothing_or_make_no_sense(self) -> None:
        """Every week keeps a study day, and times are tidy and ordered."""
        noon = MealWindow(time(12), time(13))
        bad: list[Callable[[], object]] = [
            lambda: RestRules(days_off=tuple(range(7))),
            lambda: RestRules(days_off=(7,)),
            lambda: RestRules(meals=(MealWindow(time(12), time(12, 30)),) * 4),
            lambda: RestRules(meals=(noon, MealWindow(time(12, 30), time(14)))),
            lambda: RestRules(no_study_after=time(0)),
            lambda: RestRules(no_study_before=time(0)),
            lambda: RestRules(no_study_after=time(22, 15)),
            lambda: RestRules(no_study_before=time(9), no_study_after=time(9)),
            lambda: MealWindow(time(13), time(12)),
            lambda: MealWindow(time(12, 10), time(13)),
        ]
        for index, build in enumerate(bad):
            with self.subTest(case=index), self.assertRaises(ValueError):
                build()

    def test_days_and_meals_are_normalized(self) -> None:
        """Duplicate days collapse and meals sort, so equal rules compare equal."""
        rules = RestRules(
            days_off=(SUNDAY, SATURDAY, SUNDAY),
            meals=(MealWindow(time(18), time(19)), MealWindow(time(12), time(13))),
        )
        self.assertEqual(rules.days_off, (SATURDAY, SUNDAY))
        self.assertEqual([m.start for m in rules.meals], [time(12), time(18)])
        self.assertTrue(RestRules().is_empty)
        self.assertFalse(rules.is_empty)

    def test_rule_at_names_the_rule_in_a_fixed_order(self) -> None:
        """Day off first, then meals, then the latest and earliest times."""
        rules = RestRules(
            days_off=(SUNDAY,),
            meals=(MealWindow(time(12), time(13)),),
            no_study_after=time(22),
            no_study_before=time(8),
        )

        def at(day: int, hour: int, minute: int = 0) -> RestRule | None:
            return rules.rule_at(datetime(2026, 12, day, hour, minute, tzinfo=NEW_YORK))

        self.assertIs(at(6, 12), RestRule.DAY_OFF)
        self.assertIs(at(7, 12, 30), RestRule.MEAL)
        self.assertIsNone(at(7, 13))
        self.assertIs(at(7, 22), RestRule.NO_STUDY_AFTER)
        self.assertIsNone(at(7, 21, 59))
        self.assertIs(at(7, 7, 59), RestRule.NO_STUDY_BEFORE)
        self.assertIsNone(at(7, 8))


class RestSolverTests(unittest.TestCase):
    """The solver plans around every rule and the validator enforces them."""

    def assert_valid(self, request: ScheduleRequest, result: SolveResult) -> None:
        """Require a released plan that the independent validator accepts."""
        self.assertIn(
            result.status,
            (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL, SolveStatus.TRIAGE),
        )
        partial = result.status is SolveStatus.TRIAGE
        self.assertEqual(
            validate_schedule(request, result.sessions, partial=partial), ()
        )

    def test_day_off_keeps_sunday_free(self) -> None:
        """Six hours that would spread over three days skip Sunday."""
        request = weekend()
        result = solve_schedule(request)
        self.assert_valid(request, result)
        days = local_days(result.sessions)
        self.assertNotIn(date(2026, 12, 6), days)
        self.assertEqual(sum(days.values()), 360)
        # Without the rule the load is levelled over all three days.
        free = solve_schedule(replace(request, rest=RestRules()))
        self.assertIn(date(2026, 12, 6), local_days(free.sessions))

    def test_cp_sat_path_respects_rest_too(self) -> None:
        """With the flow unavailable, CP-SAT still keeps every rule."""
        rules = RestRules(
            days_off=(SUNDAY,),
            meals=(MealWindow(time(12), time(13)),),
            no_study_after=time(21),
        )
        request = replace(
            weekend(rest=rules),
            tasks=(
                Task("lab", local(7, 17), 180),
                Task("essay", local(7, 17), 180, prerequisite_ids=("lab",)),
            ),
        )
        with patch.object(solver, "_flow_assignment", side_effect=solver._FlowError):
            result = solve_schedule(request, deterministic_time_limit=5.0)
        self.assert_valid(request, result)
        self.assertNotIn(date(2026, 12, 6), local_days(result.sessions))
        for start, end in walls(result.sessions):
            self.assertFalse(time(12) <= start < time(13))
            self.assertTrue(time(0) < end <= time(21))

    def test_meal_window_splits_a_session_and_is_never_merged_over(self) -> None:
        """Three hours in an 11-to-3 window go around a noon lunch."""
        request = ScheduleRequest(
            start_date=date(2026, 12, 7),
            timezone=ZONE,
            now=local(7, 8),
            tasks=(Task("essay", local(7, 15), 180),),
            study_windows=(TimeInterval(local(7, 11), local(7, 15)),),
            rest=RestRules(meals=(MealWindow(time(12), time(13)),)),
        )
        result = solve_schedule(request)
        self.assert_valid(request, result)
        runs = session_blocks(result.sessions)
        self.assertEqual(walls(runs), [(time(11), time(12)), (time(13), time(15))])

    def test_latest_and_earliest_times_bound_every_day(self) -> None:
        """No block starts before 8 AM or ends after 10 PM on any day."""
        request = ScheduleRequest(
            start_date=date(2026, 12, 7),
            timezone=ZONE,
            now=local(7, 0),
            tasks=(Task("thesis", local(9, 23, 30), 40 * 60),),
            rest=RestRules(no_study_after=time(22), no_study_before=time(8)),
        )
        # 40 of the 42 hours from 8 AM to 10 PM over three days.
        result = solve_schedule(request)
        self.assert_valid(request, result)
        self.assertEqual(len(result.sessions), 80)
        for start, end in walls(result.sessions):
            self.assertGreaterEqual(start, time(8))
            self.assertTrue(time(8) < end <= time(22))

    def test_validator_rejects_rest_time_unless_allowed_once(self) -> None:
        """A day-off, meal or late block is a REST violation, except once."""
        rules = RestRules(
            days_off=(SUNDAY,),
            meals=(MealWindow(time(12), time(13)),),
            no_study_after=time(22),
        )
        request = weekend(minutes=30, rest=rules)
        for start in (local(6, 10), local(5, 12, 30), local(5, 22)):
            sessions = (Session("essay", start, start + BLOCK),)
            with self.subTest(start=start):
                codes = {v.code for v in validate_schedule(request, sessions)}
                self.assertEqual(codes, {ViolationCode.REST})
                allowed = replace(request, rest_allowed_once=True)
                self.assertEqual(validate_schedule(allowed, sessions), ())

    def test_completed_work_in_rest_time_is_not_a_violation(self) -> None:
        """Study already done in what is now rest time still counts as done."""
        done = Session("essay", local(5, 7), local(5, 7, 30))
        request = replace(
            weekend(rest=RestRules(no_study_before=time(8))),
            completed_sessions=(done,),
        )
        self.assert_valid(request, solve_schedule(request))

    def test_head_starts_never_use_rest_time(self) -> None:
        """Head starts on later work use study time only, even when allowed once."""
        request = ScheduleRequest(
            start_date=date(2026, 12, 5),
            timezone=ZONE,
            now=local(5, 9),
            tasks=(Task("thesis", local(30, 17), 40 * 60),),
            rest=RestRules(days_off=(SUNDAY,), no_study_after=time(21)),
        )
        for allowed in (False, True):
            with self.subTest(allowed=allowed):
                current = replace(request, rest_allowed_once=allowed)
                result = solve_schedule(current)
                self.assertTrue(result.sessions)
                self.assertEqual(validate_schedule(request, result.sessions), ())


class RestDaylightSavingTests(unittest.TestCase):
    """Rules follow the local wall clock through both DST changes."""

    def test_fall_back_protects_both_one_oclock_hours(self) -> None:
        """On Nov 1, 2026 (25 hours) a 1-2 AM rule covers both 1 AM hours."""
        request = ScheduleRequest(
            start_date=date(2026, 11, 1),
            timezone=ZONE,
            now=datetime(2026, 11, 1, 4, tzinfo=UTC),
            tasks=(),
            rest=RestRules(
                meals=(MealWindow(time(1), time(2)),), no_study_after=time(22)
            ),
        )
        first_day = [
            s for s in request.free_block_starts() if s < local(2, 0, month=11)
        ]
        # 50 blocks, less both 1 AM hours and 10 PM to midnight.
        self.assertEqual(len(first_day), 50 - 4 - 4)
        for start in first_day:
            wall = start.astimezone(NEW_YORK).time()
            self.assertFalse(time(1) <= wall < time(2), start)
            self.assertLess(wall, time(22))
        # 6:30 UTC is 1:30 AM EST, the second 1:30 AM that day.
        second = datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
        self.assertEqual(second.astimezone(NEW_YORK).time(), time(1, 30))
        violations = validate_schedule(
            replace(request, tasks=(Task("essay", local(2, 12, month=11), 30),)),
            (Session("essay", second, second + BLOCK),),
        )
        self.assertIn(ViolationCode.REST, {v.code for v in violations})

    def test_spring_forward_skipped_hour_removes_nothing(self) -> None:
        """On Mar 8, 2026 (23 hours) a 2-3 AM rule has no clock time to cover."""
        request = ScheduleRequest(
            start_date=date(2026, 3, 8),
            timezone=ZONE,
            now=datetime(2026, 3, 8, 5, tzinfo=UTC),
            tasks=(),
            rest=RestRules(
                meals=(MealWindow(time(2), time(3)),), no_study_after=time(22)
            ),
        )
        starts = request.free_block_starts()
        first_day = [s for s in starts if s < local(9, 0, month=3)]
        self.assertEqual(len(first_day), 46 - 4)
        second_day = [
            s for s in starts if local(9, 0, month=3) <= s < local(10, 0, month=3)
        ]
        self.assertEqual(len(second_day), 48 - 2 - 4)

    def test_days_off_follow_the_local_date_across_the_change(self) -> None:
        """Sunday Nov 1 (25 hours long) stays entirely free."""
        request = ScheduleRequest(
            start_date=date(2026, 10, 31),
            timezone=ZONE,
            now=local(31, 9, month=10),
            tasks=(Task("essay", local(2, 17, month=11), 360),),
            daily_max_minutes=240,
            rest=RestRules(days_off=(SUNDAY,)),
        )
        result = solve_schedule(request)
        self.assertTrue(result.sessions)
        self.assertEqual(validate_schedule(request, result.sessions), ())
        self.assertNotIn(date(2026, 11, 1), local_days(result.sessions))


class RestShortfallTests(unittest.TestCase):
    """When rest makes the work not fit, every message says so calmly."""

    def test_infeasible_because_of_rest_says_so_and_offers_once(self) -> None:
        """Ten hours fit in three days but not in Saturday and Monday."""
        request = weekend(minutes=600)
        self.assertIn(
            solve_schedule(replace(request, rest=RestRules())).status,
            (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL),
        )
        result = solve_schedule(request)
        self.assertIs(result.status, SolveStatus.INFEASIBLE)
        text = explain_infeasible(request, TITLES)
        self.assertIn("Sundays off", text)
        self.assertIn("2 hours of rest time", text)
        self.assertIn("just this once", text)
        self.assertTrue(rest_conflict(request, result))
        self.assertFalse(rest_conflict(replace(request, rest=RestRules()), result))

    def test_allowing_rest_once_uses_only_what_is_needed(self) -> None:
        """The one-off plan takes two hours of Sunday, no more, and says so."""
        request = replace(weekend(minutes=600), rest_allowed_once=True)
        result = solve_schedule(request)
        self.assertIn(result.status, (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL))
        self.assertEqual(validate_schedule(request, result.sessions), ())
        self.assertEqual(local_days(result.sessions)[date(2026, 12, 6)], 120)
        (line,) = explain_rest(request, result.sessions)
        self.assertIn("2 hours of your rest time", line)
        self.assertIn("Sunday", line)
        self.assertFalse(rest_conflict(request, result))

    def test_no_offer_when_rest_time_cannot_help(self) -> None:
        """A deadline short before any rest time gets no "just this once"."""
        request = ScheduleRequest(
            start_date=date(2026, 12, 5),
            timezone=ZONE,
            now=local(5, 9),
            tasks=(
                # Four hours before noon, from 9 AM: short with or without rest.
                Task("essay", local(5, 12), 240),
                Task("lab", local(8, 17), 60),
            ),
            rest=RestRules(days_off=(SUNDAY,)),
        )
        result = solve_schedule(request)
        self.assertIs(result.status, SolveStatus.INFEASIBLE)
        self.assertFalse(rest_conflict(request, result))
        text = explain_infeasible(request, TITLES)
        self.assertNotIn("just this once", text)
        self.assertNotIn("rest", text)
        triage = solve_schedule(request, triage=True)
        self.assertFalse(rest_conflict(request, triage))
        self.assertNotIn(
            "just this once", explain_triage(request, triage.shortfalls, TITLES)
        )

    def test_no_offer_when_prerequisites_block_even_with_rest(self) -> None:
        """Enough capacity with rest is not a plan when the order cannot work.

        Study hours 9 to 11 with a 10-to-11 meal; A needs 90 minutes by 11
        and B, which follows A, needs 30 minutes by 10. Opening the meal
        removes every capacity shortfall, but B can never start after A.
        """
        request = ScheduleRequest(
            start_date=date(2026, 12, 7),
            timezone=ZONE,
            now=local(7, 8),
            tasks=(
                Task("lab", local(7, 11), 90),
                Task("essay", local(7, 10), 30, prerequisite_ids=("lab",)),
            ),
            study_windows=(TimeInterval(local(7, 9), local(7, 11)),),
            rest=RestRules(meals=(MealWindow(time(10), time(11)),)),
        )
        result = solve_schedule(request)
        self.assertIs(result.status, SolveStatus.INFEASIBLE)
        self.assertIs(
            solve_schedule(replace(request, rest_allowed_once=True)).status,
            SolveStatus.INFEASIBLE,
        )
        self.assertFalse(rest_conflict(request, result))
        text = explain_infeasible(request, TITLES)
        self.assertNotIn("just this once", text)
        self.assertIn("also keep 1 hour free before then", text)

    def test_allowed_once_replan_does_not_keep_old_rest_blocks(self) -> None:
        """Old blocks now in a meal move out when other time is free."""
        lunch = RestRules(meals=(MealWindow(time(12), time(13)),))
        request = replace(weekend(minutes=120, rest=lunch), daily_max_minutes=None)
        half = BLOCK
        previous = tuple(
            Session("essay", local(5, 12) + i * half, local(5, 12) + (i + 1) * half)
            for i in range(4)
        )
        allowed = replace(request, rest_allowed_once=True)
        outcome = replan_schedule(allowed, previous_sessions=previous)
        sessions = outcome.schedule.sessions
        self.assertEqual(validate_schedule(request, sessions), ())
        self.assertEqual(
            explain_rest(allowed, sessions),
            ["This plan didn't need any of your rest time after all."],
        )

    def test_borrowed_rest_is_counted_minute_by_minute(self) -> None:
        """A session only partly in rest time reports just that part."""
        rules = RestRules(days_off=(SUNDAY,), meals=(MealWindow(time(12), time(13)),))
        allowed = replace(weekend(rest=rules), rest_allowed_once=True)
        lunch = Session("essay", local(5, 11), local(5, 13))
        (line,) = explain_rest(allowed, (lunch,))
        self.assertIn("1 hour of your rest time (12:00-1:00 PM for meals)", line)
        late = Session("essay", local(5, 23, 45), local(6, 0, 15))
        (line,) = explain_rest(allowed, (late,))
        self.assertIn("15 minutes of your rest time (Sunday, your day off)", line)
        monday = Session("essay", local(7, 9), local(7, 9, 30))
        (moved,) = explain_changes(
            PlanDiff(moved=(MovedSession(late, monday),)), weekend(rest=rules), TITLES
        )
        self.assertIn("Sunday is your day off, so this moved", moved)

    def test_triage_with_days_off_reports_the_shortfall_honestly(self) -> None:
        """Triage keeps Sunday free and names rest time as the reason."""
        request = weekend(minutes=600)
        result = solve_schedule(request, triage=True)
        self.assertIs(result.status, SolveStatus.TRIAGE)
        self.assertEqual(validate_schedule(request, result.sessions, partial=True), ())
        self.assertNotIn(date(2026, 12, 6), local_days(result.sessions))
        (short,) = result.shortfalls
        self.assertEqual(short.missing_minutes, 120)
        text = explain_triage(request, result.shortfalls, TITLES)
        self.assertIn("rest time", text)
        self.assertIn("just this once", text)
        self.assertTrue(rest_conflict(request, result))

    def test_plans_name_the_rules_they_keep(self) -> None:
        """A plan with rest rules says, in one line, what it kept free."""
        rules = RestRules(
            days_off=(SATURDAY, SUNDAY),
            meals=(MealWindow(time(12), time(13)), MealWindow(time(18), time(19))),
            no_study_after=time(22),
            no_study_before=time(8, 30),
        )
        request = replace(weekend(minutes=60), rest=rules)
        (line,) = explain_rest(request, ())
        self.assertEqual(
            line,
            "Your rest is protected: Saturdays and Sundays off, 12:00-1:00 PM "
            "and 6:00-7:00 PM kept free for meals, no study before 8:30 AM, "
            "and no study after 10:00 PM.",
        )
        self.assertEqual(explain_rest(replace(request, rest=RestRules()), ()), [])


class RestReplanTests(unittest.TestCase):
    """Replans move work out of new rest time and say which rule moved it."""

    def test_new_day_off_moves_sunday_work_and_names_the_rule(self) -> None:
        """Work planned on Sunday moves when Sunday becomes a day off."""
        before = solve_schedule(replace(weekend(), rest=RestRules()))
        self.assertIn(date(2026, 12, 6), local_days(before.sessions))
        outcome = replan_schedule(weekend(), previous_sessions=before.sessions)
        self.assertNotIn(date(2026, 12, 6), local_days(outcome.schedule.sessions))
        assert outcome.changes is not None
        lines = explain_changes(outcome.changes, weekend(), TITLES)
        moved = [line for line in lines if "moved" in line]
        self.assertTrue(moved)
        for line in moved:
            self.assertIn("Sunday is your day off, so this moved", line)

    def test_meal_and_latest_time_reasons(self) -> None:
        """Each rule has its own plain reason."""
        rules = RestRules(
            meals=(MealWindow(time(12), time(13)),), no_study_after=time(21)
        )
        request = replace(weekend(minutes=60), rest=rules)
        lunch = Session("essay", local(7, 12), local(7, 12, 30))
        late = Session("essay", local(7, 21), local(7, 21, 30))
        new = Session("essay", local(7, 9), local(7, 9, 30))
        later = Session("essay", local(7, 10), local(7, 10, 30))
        lines = explain_changes(
            PlanDiff(moved=(MovedSession(lunch, new), MovedSession(late, later))),
            request,
            TITLES,
        )
        self.assertIn("12:00-1:00 PM is kept free for meals, so this moved", lines[0])
        self.assertIn("you don't study after 9:00 PM, so this moved", lines[1])
        # A block that moved for other reasons keeps the usual wording.
        (other,) = explain_changes(
            PlanDiff(moved=(MovedSession(new, later),)), request, TITLES
        )
        self.assertTrue(other.endswith("because other changes needed that time."))


if __name__ == "__main__":
    unittest.main()
