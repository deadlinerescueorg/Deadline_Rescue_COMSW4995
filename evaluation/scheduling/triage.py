"""Triage split: overloaded requests scored against an exhaustive optimum.

Every case is infeasible as a complete plan (the feasibility oracle proves
it), small enough for ``oracle.triage_optimum`` to search every assignment,
and mixes priorities with one hard rule that shapes the trade-off: a
deadline, the daily limit, busy time, prerequisites or completed work. The
solver passes a case when its triage plan validates (with both the
scheduling validator and the oracle's own checker, as partial plans), is
labelled ``triage`` with exactly the shortfalls its sessions leave, and its
importance-weighted shortfall equals the oracle's optimum.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from scheduling.models import (
    BLOCK,
    BusyInterval,
    Importance,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)
from scheduling.solver import solve_schedule
from scheduling.validation import task_shortfalls, validate_schedule, weighted_shortfall

from .oracle import check, label, triage_optimum

LOW, NORMAL, HIGH = Importance.LOW, Importance.NORMAL, Importance.HIGH
VARIANTS = 2
ZONES = ("America/New_York", "Europe/Berlin", "Asia/Kathmandu", "UTC")


@dataclass(frozen=True)
class TriageCase:
    """An overloaded request and the oracle's least weighted shortfall."""

    case_id: str
    request: ScheduleRequest
    optimum: int


@dataclass(frozen=True)
class TriageResult:
    """How the solver's triage plan compares with the oracle."""

    case_id: str
    status: str
    oracle_weighted_shortfall: int
    solver_weighted_shortfall: int
    matches_oracle: bool
    valid: bool
    shortfalls: tuple[tuple[str, int, int], ...]


def _start(variant: int, family: int) -> tuple[date, str, datetime]:
    """Pick a day and zone per case and return 09:00 local time in UTC."""
    day = date(2026, 11, 25) + timedelta(days=(variant + family) % 5)
    zone = ZONES[(variant + family) % len(ZONES)]
    return day, zone, datetime.combine(day, time(9), ZoneInfo(zone)).astimezone(UTC)


@dataclass(frozen=True)
class _Extras:
    """Optional inputs of one case, in 30-minute blocks from 09:00 local.

    ``busy`` lists blocked offsets, ``second_day`` offers that many blocks
    from 09:00 the next morning, and ``completed`` records that many blocks
    already done just before 09:00 (they count against the daily limit).
    """

    busy: tuple[int, ...] = ()
    daily_max_minutes: int | None = None
    second_day: int = 0
    completed: int = 0


# Shared default for cases without extras; frozen, so safe to reuse.
_NO_EXTRAS = _Extras()


TaskSpec = tuple[str, int, int, Importance, tuple[str, ...]]


def _request(
    variant: int,
    family: int,
    blocks: int,
    tasks: Sequence[TaskSpec],
    extras: _Extras = _NO_EXTRAS,
) -> ScheduleRequest:
    """Offer ``blocks`` study blocks from 09:00 local, with ``now`` at 09:00.

    Each task is (id, due after this many blocks, minutes, importance,
    prerequisites).
    """
    day, zone, start = _start(variant, family)
    windows = [TimeInterval(start, start + blocks * BLOCK)]
    if extras.second_day:
        tomorrow = start + timedelta(days=1)
        windows.append(TimeInterval(tomorrow, tomorrow + extras.second_day * BLOCK))
    return ScheduleRequest(
        day,
        zone,
        start,
        tuple(
            Task(task_id, start + due * BLOCK, minutes, prerequisites, importance)
            for task_id, due, minutes, importance, prerequisites in tasks
        ),
        busy=tuple(
            BusyInterval(start + offset * BLOCK, start + (offset + 1) * BLOCK)
            for offset in extras.busy
        ),
        study_windows=tuple(windows),
        daily_max_minutes=extras.daily_max_minutes,
        completed_sessions=tuple(
            Session("done", start - (index + 1) * BLOCK, start - index * BLOCK)
            for index in range(extras.completed)
        ),
    )


def _families(variant: int) -> dict[str, ScheduleRequest]:
    """Build one request per family for this variant."""
    v = variant
    return {
        "importance_over_deadline": _request(
            v,
            0,
            4 + v,
            (
                ("early", 2, 60, LOW, ()),
                ("late", 4 + v, 90 + 30 * v, HIGH, ()),
                ("mid", 3, 30, NORMAL, ()),
            ),
        ),
        "three_levels": _request(
            v,
            1,
            5,
            (
                ("low", 5, 90, LOW, ()),
                ("normal", 5, 60 + 30 * v, NORMAL, ()),
                ("high", 5, 90, HIGH, ()),
            ),
        ),
        "rounding": _request(
            v,
            2,
            4,
            (
                ("a", 4, 45, NORMAL, ()),
                ("b", 4, 75 - 30 * v, HIGH, ()),
                ("c", 3, 50, LOW, ()),
            ),
        ),
        "daily_limit": _request(
            v,
            3,
            5,
            (
                ("today", 5, 90, NORMAL, ()),
                ("tomorrow", 52, 120, HIGH, ()),
                ("extra", 52, 60, LOW, ()),
            ),
            _Extras(daily_max_minutes=60 + 30 * v, second_day=4),
        ),
        "busy_time": _request(
            v,
            4,
            7,
            (
                ("lab", 3, 60, HIGH, ()),
                ("essay", 7, 120, NORMAL, ()),
                ("quiz", 5, 60, LOW, ()),
            ),
            _Extras(busy=(1, 4 + v)),
        ),
        "prerequisite": _request(
            v,
            5,
            5,
            (
                ("read", 5, 90, LOW, ()),
                ("write", 5, 60 + 30 * v, HIGH, ("read",)),
                ("other", 3, 60, NORMAL, ()),
            ),
        ),
        "chain": _request(
            v,
            6,
            6,
            (
                ("outline", 6, 60, NORMAL, ()),
                ("draft", 6, 90, HIGH, ("outline",)),
                ("polish", 6, 60, LOW, ("draft",)),
                ("side", 2 + v, 60, NORMAL, ()),
            ),
        ),
        "dependent_due_first": _request(
            v,
            7,
            5,
            (
                ("prep", 5, 90, NORMAL, ()),
                ("check", 2 + v, 60, HIGH, ("prep",)),
                ("later", 5, 60, LOW, ()),
            ),
        ),
        "completed_work": _request(
            v,
            8,
            5,
            (
                ("a", 5, 90, HIGH, ()),
                ("b", 5, 90, NORMAL, ()),
            ),
            _Extras(daily_max_minutes=150 - 30 * v, completed=2),
        ),
    }


def triage_cases() -> tuple[TriageCase, ...]:
    """Build the triage split, each labelled with the oracle's optimum.

    Raises:
        ValueError: If a case fits as a complete plan, since it would not
            exercise triage.
    """
    cases: list[TriageCase] = []
    for variant in range(VARIANTS):
        for family, request in _families(variant).items():
            case_id = f"triage-{family}-{variant + 1:02}"
            if label(request).feasible is not False:
                raise ValueError(f"{case_id} must not fit as a complete plan.")
            cases.append(TriageCase(case_id, request, triage_optimum(request)[0]))
    return tuple(cases)


def assess_triage(
    case: TriageCase, sessions: Sequence[Session], status: str
) -> TriageResult:
    """Score one triage plan against the oracle and both checkers."""
    request = case.request
    valid = (
        status == "triage"
        and not validate_schedule(request, sessions, partial=True)
        and not check(request, sessions, partial=True)
    )
    weighted = weighted_shortfall(request, sessions)
    return TriageResult(
        case.case_id,
        status,
        case.optimum,
        weighted,
        weighted == case.optimum,
        valid,
        tuple(
            (item.task_id, item.planned_minutes, item.remaining_minutes)
            for item in task_shortfalls(request, sessions)
        ),
    )


def run_triage(
    cases: Sequence[TriageCase],
    *,
    time_limit_seconds: float,
    deterministic_limit: float,
) -> tuple[TriageResult, ...]:
    """Solve each case with ``triage=True`` and score it."""
    results: list[TriageResult] = []
    for case in cases:
        result = solve_schedule(
            case.request,
            time_limit_seconds=time_limit_seconds,
            deterministic_time_limit=deterministic_limit,
            triage=True,
        )
        results.append(assess_triage(case, result.sessions, result.status.value))
    return tuple(results)


def triage_summary(rows: Sequence[TriageResult]) -> dict[str, int]:
    """Count cases, valid labelled plans and exact oracle matches."""
    return {
        "cases": len(rows),
        "valid_triage_plans": sum(row.valid for row in rows),
        "matches_oracle": sum(row.matches_oracle for row in rows),
        "oracle_weighted_shortfall": sum(row.oracle_weighted_shortfall for row in rows),
        "solver_weighted_shortfall": sum(row.solver_weighted_shortfall for row in rows),
    }
