"""Rest split: plans that must keep the student's days off, meals and hours.

Each case sets rest rules (days off, up to three protected meal times, an
earliest and a latest study time) in a real IANA zone, including both
daylight-saving changes and a zone with a 45-minute offset, and says what
planning it should give: a plan, a proof that the work cannot fit, or a
triage plan. One case allows rest time once and one replans an older plan
into a new day off.

A case passes when:

* the outcome is the expected one and the oracle's independent, rest-aware
  label does not contradict it (an infeasible case must also fit once its
  rest rules are dropped, so rest is what makes it not fit);
* a plan validates with the scheduling validator and with the oracle's own
  checker (as a partial plan for triage);
* no planned minute falls in rest time, checked minute by minute with the
  oracle's ``in_rest``, or, for the allowed-once case, exactly the expected
  rest minutes are used (rest time only where nothing else is left);
* a triage plan leaves exactly the expected minutes unplanned.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from scheduling.models import (
    BLOCK_MINUTES,
    MealWindow,
    RestRules,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.replan import replan_schedule
from scheduling.solver import SolveResult, SolveStatus, solve_schedule
from scheduling.validation import task_shortfalls, validate_schedule

from .oracle import check, in_rest, label

NEW_YORK = "America/New_York"
BERLIN = "Europe/Berlin"
KATHMANDU = "Asia/Kathmandu"
SATURDAY, SUNDAY = 5, 6  # date.weekday()
PLANNED = (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL)


@dataclass(frozen=True)
class RestCase:
    """A request with rest rules and what planning it should give.

    ``expected`` is ``planned``, ``infeasible`` or ``triage``. ``previous``
    makes the case a replan of those sessions. ``rest_minutes`` is how much
    rest time an allowed-once plan should use; ``missing_minutes`` is a
    triage plan's expected unplanned work.
    """

    case_id: str
    description: str
    request: ScheduleRequest
    expected: str
    triage: bool = False
    previous: tuple[Session, ...] = ()
    rest_minutes: int = 0
    missing_minutes: int = 0


@dataclass(frozen=True)
class RestResult:
    """How one case went (see the module docstring for the pass rule)."""

    case_id: str
    status: str
    expected: str
    oracle: str
    oracle_without_rest: str
    valid: bool
    rest_kept: bool
    rest_minutes_used: int
    missing_minutes: int
    planned_blocks: int
    passed: bool


def _at(zone: str, day: date, hour: int, minute: int = 0) -> datetime:
    """Return a local wall-clock time in ``zone`` as a UTC instant."""
    return datetime.combine(day, time(hour, minute), ZoneInfo(zone)).astimezone(UTC)


def _weekend(
    minutes: int = 0,
    *,
    tasks: tuple[Task, ...] = (),
    rest: RestRules | None = None,
    daily_max_minutes: int | None = 240,
    rest_allowed_once: bool = False,
) -> ScheduleRequest:
    """Plan from Saturday Dec 5, 9 AM (New York), 4 h a day, Sunday off.

    By default one essay of ``minutes`` is due Monday Dec 7 at 5 PM: Saturday,
    Sunday and Monday give 12 hours, and with Sunday off, 8.
    """
    essay = Task("essay", _at(NEW_YORK, date(2026, 12, 7), 17), minutes)
    return ScheduleRequest(
        start_date=date(2026, 12, 5),
        timezone=NEW_YORK,
        now=_at(NEW_YORK, date(2026, 12, 5), 9),
        tasks=tasks or (essay,),
        daily_max_minutes=daily_max_minutes,
        rest=RestRules(days_off=(SUNDAY,)) if rest is None else rest,
        rest_allowed_once=rest_allowed_once,
    )


def _noon() -> MealWindow:
    """Lunch from noon to 1 PM."""
    return MealWindow(time(12), time(13))


def rest_cases() -> tuple[RestCase, ...]:
    """Build the fixed rest cases."""
    december = date(2026, 12, 7)  # A Monday.
    friday = date(2026, 12, 4)
    weekend_free = solve_schedule(_weekend(360, rest=RestRules()))
    return (
        RestCase(
            "day-off-sunday",
            "Six hours over a weekend skip Sunday, a day off.",
            _weekend(360),
            "planned",
        ),
        RestCase(
            "weekend-off-berlin",
            "Eight hours due Monday evening fit Friday and Monday, not the weekend.",
            ScheduleRequest(
                start_date=friday,
                timezone=BERLIN,
                now=_at(BERLIN, friday, 9),
                tasks=(Task("report", _at(BERLIN, december, 18), 480),),
                daily_max_minutes=300,
                rest=RestRules(days_off=(SATURDAY, SUNDAY)),
            ),
            "planned",
        ),
        RestCase(
            "meal-splits-a-session",
            "Three hours in an 11-to-3 window go around a noon lunch.",
            ScheduleRequest(
                start_date=december,
                timezone=NEW_YORK,
                now=_at(NEW_YORK, december, 8),
                tasks=(Task("essay", _at(NEW_YORK, december, 15), 180),),
                study_windows=(
                    TimeInterval(
                        _at(NEW_YORK, december, 11), _at(NEW_YORK, december, 15)
                    ),
                ),
                rest=RestRules(meals=(_noon(),)),
            ),
            "planned",
        ),
        RestCase(
            "three-meals-kathmandu",
            "Twenty hours over three days keep three meals free at UTC+5:45.",
            ScheduleRequest(
                start_date=december,
                timezone=KATHMANDU,
                now=_at(KATHMANDU, december, 7),
                tasks=(Task("thesis", _at(KATHMANDU, date(2026, 12, 9), 22), 20 * 60),),
                rest=RestRules(
                    meals=(
                        MealWindow(time(8), time(9)),
                        MealWindow(time(12, 30), time(13, 30)),
                        MealWindow(time(19), time(20)),
                    ),
                    no_study_after=time(23),
                ),
            ),
            "planned",
        ),
        RestCase(
            "study-bounds",
            "Forty of the 42 hours from 8 AM to 10 PM over three days.",
            ScheduleRequest(
                start_date=december,
                timezone=NEW_YORK,
                now=_at(NEW_YORK, december, 0),
                tasks=(
                    Task("thesis", _at(NEW_YORK, date(2026, 12, 9), 23, 30), 40 * 60),
                ),
                rest=RestRules(no_study_after=time(22), no_study_before=time(8)),
            ),
            "planned",
        ),
        RestCase(
            "dst-fall-back",
            "On Nov 1 a 1-2 AM rule covers both 1 AM hours; 2.5 hours fit exactly.",
            ScheduleRequest(
                start_date=date(2026, 11, 1),
                timezone=NEW_YORK,
                now=datetime(2026, 11, 1, 4, tzinfo=UTC),
                tasks=(Task("essay", _at(NEW_YORK, date(2026, 11, 1), 3, 30), 150),),
                rest=RestRules(meals=(MealWindow(time(1), time(2)),)),
            ),
            "planned",
        ),
        RestCase(
            "dst-spring-forward",
            "On Mar 29 in Berlin a 2-3 AM rule covers nothing; 2 hours fit exactly.",
            ScheduleRequest(
                start_date=date(2026, 3, 29),
                timezone=BERLIN,
                now=_at(BERLIN, date(2026, 3, 29), 0),
                tasks=(Task("essay", _at(BERLIN, date(2026, 3, 29), 4), 120),),
                rest=RestRules(
                    meals=(MealWindow(time(2), time(3)),), no_study_before=time(1)
                ),
            ),
            "planned",
        ),
        RestCase(
            "rest-makes-it-not-fit",
            "Ten hours fit in three days, but not with Sunday off.",
            _weekend(600),
            "infeasible",
        ),
        RestCase(
            "rest-triage",
            "The best plan anyway keeps Sunday free and leaves two hours out.",
            _weekend(600),
            "triage",
            triage=True,
            missing_minutes=120,
        ),
        RestCase(
            "allow-rest-once",
            "Allowed once, the plan borrows only the two hours it needs.",
            _weekend(600, rest_allowed_once=True),
            "planned",
            rest_minutes=120,
        ),
        RestCase(
            "rest-with-prerequisites",
            "A lab, then an essay, around Sunday, lunch and a 9 PM stop.",
            _weekend(
                0,
                tasks=(
                    Task("lab", _at(NEW_YORK, december, 17), 180),
                    Task(
                        "essay",
                        _at(NEW_YORK, december, 17),
                        180,
                        prerequisite_ids=("lab",),
                    ),
                ),
                rest=RestRules(
                    days_off=(SUNDAY,),
                    meals=(_noon(),),
                    no_study_after=time(21),
                ),
            ),
            "planned",
        ),
        RestCase(
            "head-start-on-study-days",
            "A head start on work due later stays off Sundays and before 9 PM.",
            _weekend(
                0,
                tasks=(Task("thesis", _at(NEW_YORK, date(2026, 12, 30), 17), 2400),),
                daily_max_minutes=None,
                rest=RestRules(days_off=(SUNDAY,), no_study_after=time(21)),
            ),
            "planned",
        ),
        RestCase(
            "replan-into-day-off",
            "A plan made before Sunday became a day off moves its Sunday work.",
            _weekend(360),
            "planned",
            previous=weekend_free.sessions,
        ),
    )


def _rest_minutes(request: ScheduleRequest, sessions: Sequence[Session]) -> int:
    """Total planned minutes in rest time, by the oracle's own rest test."""
    hard = replace(request, rest_allowed_once=False)
    return sum(BLOCK_MINUTES for s in sessions if in_rest(hard, s.start, s.end))


def _verdict(value: bool | None) -> str:
    """Name an oracle verdict."""
    return {True: "fits", False: "does_not_fit", None: "undetermined"}[value]


def assess_rest(case: RestCase, result: SolveResult) -> RestResult:
    """Score one outcome (see the module docstring)."""
    request, sessions = case.request, result.sessions
    targets = request.head_start_targets()
    required = replace(
        request, tasks=tuple(t for t in request.tasks if t.id not in targets)
    )
    # Head starts are soft, so the oracle labels the required work alone.
    oracle = label(required).feasible
    without = label(replace(required, rest=RestRules())).feasible
    status = {
        SolveStatus.FEASIBLE: "planned",
        SolveStatus.OPTIMAL: "planned",
    }.get(result.status, result.status.value)
    triage = result.status is SolveStatus.TRIAGE
    capped = replace(
        request,
        tasks=tuple(
            replace(task, remaining_minutes=targets[task.id] * BLOCK_MINUTES)
            if task.id in targets
            else task
            for task in request.tasks
        ),
    )
    if result.status in (*PLANNED, SolveStatus.TRIAGE):
        partial = triage or bool(targets)
        valid = not validate_schedule(request, sessions, partial=triage) and not check(
            capped, sessions, partial=partial
        )
    else:
        valid = result.status is SolveStatus.INFEASIBLE and oracle is not True
        if case.expected == "infeasible":
            # Rest must be what makes it not fit.
            valid = valid and without is True
    used = _rest_minutes(request, sessions)
    rest_kept = used == case.rest_minutes
    missing = sum(item.missing_minutes for item in task_shortfalls(request, sessions))
    if not triage:
        missing = 0
    return RestResult(
        case.case_id,
        status,
        case.expected,
        _verdict(oracle),
        _verdict(without),
        valid,
        rest_kept,
        used,
        missing,
        len(sessions),
        status == case.expected
        and valid
        and rest_kept
        and missing == case.missing_minutes,
    )


def run_rest(
    cases: Sequence[RestCase],
    *,
    time_limit_seconds: float,
    deterministic_limit: float,
) -> tuple[RestResult, ...]:
    """Solve (or replan) and score every case."""
    rows = []
    for case in cases:
        if case.previous:
            result = replan_schedule(
                case.request,
                previous_sessions=case.previous,
                time_limit_seconds=time_limit_seconds,
                deterministic_time_limit=deterministic_limit,
                triage=case.triage,
            ).schedule
        else:
            result = solve_schedule(
                case.request,
                time_limit_seconds=time_limit_seconds,
                deterministic_time_limit=deterministic_limit,
                triage=case.triage,
            )
        rows.append(assess_rest(case, result))
    return tuple(rows)


def rest_summary(rows: Sequence[RestResult]) -> dict[str, int]:
    """Total the rest checks."""
    return {
        "cases": len(rows),
        "passed": sum(row.passed for row in rows),
        "valid": sum(row.valid for row in rows),
        "rest_kept": sum(row.rest_kept for row in rows),
        "rest_minutes_used": sum(row.rest_minutes_used for row in rows),
        "planned_blocks": sum(row.planned_blocks for row in rows),
    }
