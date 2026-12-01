"""Fixed two-turn planning scenarios with independently constructed gold labels.

The development and held-out splits are small hand-built variants of the same
ten families (held-out cases are unseen variants, not unseen structures). The
stress split adds genuinely different structures: full 14-day open horizons
with 25-30 tasks, mixed deadlines with daily caps, chained prerequisites, DST
weeks and infeasibility that comes from deadline or cap structure rather than
total capacity. Its labels and witnesses come from ``evaluation_oracle``,
which shares no code with the solver or the validator.
"""

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from typing import Literal
from zoneinfo import ZoneInfo

from .evaluation_oracle import label
from .models import (
    BLOCK,
    BLOCK_MINUTES,
    BusyInterval,
    LoggedWork,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)

Split = Literal["development", "held_out", "stress"]
DEVELOPMENT_VARIANTS = 2
VARIANTS = 6
ZONES = (
    "America/New_York",
    "UTC",
    "America/Chicago",
    "America/Los_Angeles",
    "Asia/Kathmandu",
    "Europe/Berlin",
)


@dataclass(frozen=True)
class Scenario:
    """A confirmed earlier plan followed by an explicit change and gold evidence."""

    family: str
    variant: int
    original: ScheduleRequest
    previous: tuple[Session, ...]
    request: ScheduleRequest
    witness: tuple[Session, ...] | None
    evidence: str
    partition: Split | None = None

    @property
    def case_id(self) -> str:
        """Stable identifier used in benchmark output."""
        return f"{self.family}-{self.variant + 1:02}"

    @property
    def split(self) -> Split:
        """The reserved partition determined before any solver run."""
        if self.partition is not None:
            return self.partition
        return "development" if self.variant < DEVELOPMENT_VARIANTS else "held_out"


def _blocks(task: str, start: datetime, count: int) -> tuple[Session, ...]:
    return tuple(
        Session(task, start + index * BLOCK, start + (index + 1) * BLOCK)
        for index in range(count)
    )


def _window(variant: int, blocks: int, tasks: tuple[Task, ...] = ()) -> ScheduleRequest:
    day = date(2026, 11, 25) + timedelta(days=variant)
    zone = ZoneInfo(ZONES[variant])
    start = datetime.combine(day, time(9), zone).astimezone(UTC)
    return ScheduleRequest(
        day,
        zone.key,
        start,
        tasks,
        study_windows=(TimeInterval(start, start + blocks * BLOCK),),
    )


def _single(variant: int, blocks: int, capacity: int) -> ScheduleRequest:
    request = _window(variant, capacity)
    task = Task(
        "work", request.now + capacity * BLOCK, blocks * BLOCK_MINUTES - variant
    )
    return replace(request, tasks=(task,))


def _busy(variant: int) -> Scenario:
    blocks = 2 + variant
    original = _single(variant, blocks, blocks + 2)
    at = original.now
    lost = 1 + variant % 2
    revised = replace(
        original,
        busy=(
            BusyInterval(at + timedelta(minutes=5), at + BLOCK - timedelta(minutes=5)),
            BusyInterval(at + timedelta(minutes=20), at + lost * BLOCK),
        ),
    )
    return Scenario(
        "busy",
        variant,
        original,
        _blocks("work", at, blocks),
        revised,
        _blocks("work", at + lost * BLOCK, blocks),
        "Two overlapping appointments leave the later whole blocks free.",
    )


def _missed(variant: int) -> Scenario:
    blocks = 2 + variant % 4
    missed = 1 + variant % 2
    original = _single(variant, blocks, blocks + missed)
    at = original.now
    revised = replace(original, now=at + missed * BLOCK - timedelta(minutes=1))
    return Scenario(
        "missed",
        variant,
        original,
        _blocks("work", at, blocks),
        revised,
        _blocks("work", at + missed * BLOCK, blocks),
        "The elapsed blocks earn no credit and later whole blocks cover the work.",
    )


def _progress(variant: int) -> Scenario:
    blocks = 3 + variant
    done = 1 + variant % 2
    initial = _single(variant, blocks, blocks + 1)
    original = replace(initial, daily_max_minutes=blocks * BLOCK_MINUTES)
    previous = _blocks("work", original.now, blocks)
    revised = replace(
        original,
        now=previous[done - 1].end,
        tasks=(
            replace(
                original.tasks[0], remaining_minutes=(blocks - done) * BLOCK_MINUTES
            ),
        ),
        completed_sessions=previous[:done],
    )
    return Scenario(
        "progress",
        variant,
        original,
        previous,
        revised,
        previous[done:],
        "Completed blocks use today's budget and reduce the remaining estimate.",
    )


def _estimate(variant: int) -> Scenario:
    blocks = 1 + variant % 3
    increased = blocks + 1 + variant % 2
    original = _single(variant, blocks, increased + 1)
    revised = replace(
        original,
        tasks=(
            replace(
                original.tasks[0], remaining_minutes=(increased - 1) * BLOCK_MINUTES + 1
            ),
        ),
    )
    return Scenario(
        "estimate",
        variant,
        original,
        _blocks("work", original.now, blocks),
        revised,
        _blocks("work", original.now, increased),
        "The revised minute estimate rounds upward and still fits before the deadline.",
    )


def _clock_change(variant: int) -> Scenario:
    fall = variant % 2 == 0
    day = date(2026, 11, 1) if fall else date(2026, 3, 8)
    start = datetime.combine(day, time(5 if fall else 6), UTC)
    blocks = 2 + variant % 3
    cutoff = start + (blocks + 1) * BLOCK
    original = ScheduleRequest(
        day,
        "America/New_York",
        start,
        (Task("work", cutoff, blocks * BLOCK_MINUTES),),
        study_windows=(TimeInterval(start, cutoff),),
        daily_max_minutes=blocks * BLOCK_MINUTES,
    )
    revised = replace(original, busy=(BusyInterval(start, start + BLOCK),))
    event = "repeated hour" if fall else "skipped hour"
    return Scenario(
        "clock_change",
        variant,
        original,
        _blocks("work", start, blocks),
        revised,
        _blocks("work", start + BLOCK, blocks),
        f"Remaining UTC blocks span the local {event} and fit the daily limit.",
    )


def _load(variant: int) -> Scenario:
    initial = _window(variant, 7)
    starts = tuple(initial.now + timedelta(days=day) for day in range(5))
    windows = tuple(TimeInterval(start, start + 7 * BLOCK) for start in starts)
    count = 10 + 4 * variant
    previous = tuple(
        Session(
            f"c{index // 6 + 1}-{index % 6 + 1}",
            starts[index // 6] + index % 6 * BLOCK,
            starts[index // 6] + (index % 6 + 1) * BLOCK,
        )
        for index in range(count)
    )
    tasks = tuple(
        Task(block.task_id, windows[index // 6].end, BLOCK_MINUTES)
        for index, block in enumerate(previous)
    )
    original = replace(
        initial, tasks=tasks, study_windows=windows, daily_max_minutes=6 * BLOCK_MINUTES
    )
    blocked = previous[variant]
    revised = replace(original, busy=(BusyInterval(blocked.start, blocked.end),))
    spare = Session(blocked.task_id, windows[0].end - BLOCK, windows[0].end)
    witness = tuple(spare if block == blocked else block for block in previous)
    return Scenario(
        "load",
        variant,
        original,
        previous,
        revised,
        witness,
        "The affected course can use the spare block on its assigned day.",
    )


def _deadline(variant: int) -> Scenario:
    blocks = 2 + variant
    original = _single(variant, blocks, blocks)
    revised = replace(
        original,
        tasks=(
            replace(
                original.tasks[0],
                due=original.tasks[0].due - timedelta(minutes=1 + variant),
            ),
        ),
    )
    return Scenario(
        "deadline",
        variant,
        original,
        _blocks("work", original.now, blocks),
        revised,
        None,
        f"The earlier deadline permits {blocks - 1} of {blocks} required blocks.",
    )


def _daily_limit(variant: int) -> Scenario:
    blocks = 2 + variant
    original = _single(variant, blocks, blocks + 2)
    revised = replace(original, daily_max_minutes=blocks * BLOCK_MINUTES - 5 - variant)
    return Scenario(
        "daily_limit",
        variant,
        original,
        _blocks("work", original.now, blocks),
        revised,
        None,
        f"The one local day allows at most {blocks - 1} blocks for {blocks} required.",
    )


def _dependency(variant: int) -> Scenario:
    count = 1 + variant % 3
    initial = _window(variant, count + 2)
    at = initial.now
    prep = Task("prep", at + (count + 2) * BLOCK, count * BLOCK_MINUTES)
    deliver = Task("deliver", at + count * BLOCK, BLOCK_MINUTES)
    original = replace(initial, tasks=(prep, deliver))
    previous = (*_blocks("deliver", at, 1), *_blocks("prep", at + BLOCK, count))
    revised = replace(
        original, tasks=(prep, replace(deliver, prerequisite_ids=("prep",)))
    )
    return Scenario(
        "dependency",
        variant,
        original,
        previous,
        revised,
        None,
        f"The prerequisite makes {count + 1} blocks share the first {count} slots.",
    )


def _competing(variant: int) -> Scenario:
    first = 1 + variant % 3
    second = 2 + variant % 4
    total = first + second
    initial = _window(variant, total)
    at = initial.now
    due = at + total * BLOCK
    first_task = Task("a", due, first * BLOCK_MINUTES)
    second_task = Task("b", due, second * BLOCK_MINUTES)
    original = replace(initial, tasks=(first_task, second_task))
    previous = (*_blocks("a", at, first), *_blocks("b", at + first * BLOCK, second))
    revised = replace(
        original,
        tasks=(
            replace(first_task, due=due - BLOCK),
            replace(second_task, due=due - BLOCK),
        ),
    )
    return Scenario(
        "competing",
        variant,
        original,
        previous,
        revised,
        None,
        f"The two assignments need {total} blocks inside {total - 1} slots.",
    )


def evaluation_cases() -> tuple[Scenario, ...]:
    """Build the immutable development and held-out scenario partitions."""
    families = (
        _busy,
        _missed,
        _progress,
        _estimate,
        _clock_change,
        _load,
        _deadline,
        _daily_limit,
        _dependency,
        _competing,
    )
    return tuple(family(variant) for variant in range(VARIANTS) for family in families)


def _local(day: date, hour: int, zone: str) -> datetime:
    """Return a local wall-clock hour on a day as a UTC instant."""
    return datetime.combine(day, time(hour), ZoneInfo(zone)).astimezone(UTC)


def _crunch(
    day: date,
    zone: str,
    load: tuple[int, int],
    *,
    chained: bool = False,
    cap: int | None = None,
) -> ScheduleRequest:
    """Build an open-horizon request with staggered evening deadlines.

    The student starts at 13:00 local on the first day. Task ``i`` is due at
    17:00-22:00 local on one of the next 13 days. ``chained`` links each run
    of three tasks into a prerequisite chain. ``load`` is (task count, base
    minutes per task); later tasks add 15-45 minutes.
    """
    count, minutes = load
    tasks = tuple(
        Task(
            f"s{index:02}",
            _local(
                day + timedelta(days=1 + index * 12 // (count - 1)),
                17 + index % 6,
                zone,
            ),
            minutes + 15 * (index % 4),
            (f"s{index - 1:02}",) if chained and index % 3 else (),
        )
        for index in range(count)
    )
    return ScheduleRequest(
        day, zone, _local(day, 13, zone), tasks, daily_max_minutes=cap
    )


def _afternoons(request: ScheduleRequest, days: range) -> tuple[BusyInterval, ...]:
    """Block 14:00-16:00 local on the given day offsets."""
    return tuple(
        BusyInterval(
            _local(request.start_date + timedelta(days=offset), 14, request.timezone),
            _local(request.start_date + timedelta(days=offset), 16, request.timezone),
        )
        for offset in days
    )


def _grow(
    request: ScheduleRequest, ids: tuple[str, ...], extra: int
) -> ScheduleRequest:
    """Add ``extra`` minutes to the named tasks."""
    return replace(
        request,
        tasks=tuple(
            replace(task, remaining_minutes=task.remaining_minutes + extra)
            if task.id in ids
            else task
            for task in request.tasks
        ),
    )


def _stress_scenario(
    family: str, original: ScheduleRequest, revised: ScheduleRequest, change: str
) -> Scenario:
    """Label both turns with the independent oracle and build the scenario."""
    before = label(original)
    if not before.feasible or before.witness is None:
        raise ValueError(f"The {family} baseline must be provably feasible.")
    after = label(revised)
    if after.feasible is None:
        raise ValueError(f"The oracle cannot settle the {family} scenario.")
    verdict = "feasible" if after.feasible else "infeasible"
    return Scenario(
        family,
        0,
        original,
        before.witness,
        revised,
        after.witness,
        f"{change} Oracle ({after.method}): {verdict}.",
        "stress",
    )


@cache
def stress_cases() -> tuple[Scenario, ...]:
    """Build the 12 stress scenarios (labels from the independent oracle)."""
    new_york = _crunch(date(2026, 11, 30), "America/New_York", (30, 390))
    berlin = _crunch(date(2026, 12, 7), "Europe/Berlin", (28, 400))
    kolkata = _crunch(date(2027, 1, 11), "Asia/Kolkata", (25, 270), cap=660)
    capped = _crunch(date(2026, 11, 30), "America/Chicago", (26, 240), cap=600)
    chained = _crunch(date(2026, 11, 30), "America/New_York", (27, 390), chained=True)
    late_prerequisite = _crunch(date(2026, 12, 14), "UTC", (25, 300))
    fall = _crunch(date(2026, 10, 29), "America/New_York", (26, 280), cap=720)
    spring = _crunch(date(2026, 3, 5), "America/Chicago", (25, 240), cap=540)
    london = _crunch(date(2026, 10, 22), "Europe/London", (27, 360), chained=True)
    sydney = _crunch(date(2026, 10, 1), "Australia/Sydney", (25, 380))
    history = _crunch(date(2026, 11, 30), "America/Los_Angeles", (25, 200), cap=480)
    progress = _crunch(date(2026, 11, 30), "America/Denver", (28, 360), cap=900)
    first_day = history.start_date
    done = tuple(
        Session(
            "s00",
            _local(first_day, 9, history.timezone) + index * BLOCK,
            _local(first_day, 9, history.timezone) + (index + 1) * BLOCK,
        )
        for index in range(4)
    )
    early = progress.tasks[0]
    progress_done = tuple(
        Session(
            early.id,
            _local(first_day, 10, progress.timezone) + index * BLOCK,
            _local(first_day, 10, progress.timezone) + (index + 1) * BLOCK,
        )
        for index in range(3)
    )
    tonight = _local(first_day, 22, history.timezone)
    return (
        _stress_scenario(
            "open_afternoons",
            new_york,
            replace(new_york, busy=_afternoons(new_york, range(1, 14, 2))),
            "Thirty tasks over the full horizon lose seven afternoons.",
        ),
        _stress_scenario(
            "open_estimates",
            berlin,
            _grow(berlin, ("s03", "s09", "s15", "s21", "s27"), 60),
            "Five of 28 estimates grow by an hour each.",
        ),
        _stress_scenario(
            "open_cap",
            kolkata,
            replace(kolkata, daily_max_minutes=600),
            "A 25-task load keeps fitting after the daily cap drops to 10 hours.",
        ),
        _stress_scenario(
            "cap_deadline_cluster",
            capped,
            _grow(capped, ("s00", "s01", "s02", "s03"), 240),
            "Four early tasks grow by four hours; total work still fits the "
            "fortnight, but not the capped days before their deadlines.",
        ),
        _stress_scenario(
            "chained_afternoons",
            chained,
            replace(chained, busy=_afternoons(chained, range(2, 14, 3))),
            "Nine three-task prerequisite chains lose four afternoons.",
        ),
        _stress_scenario(
            "late_prerequisite",
            late_prerequisite,
            _grow(
                replace(
                    late_prerequisite,
                    tasks=(
                        *late_prerequisite.tasks[:-1],
                        replace(
                            late_prerequisite.tasks[-1],
                            due=_local(late_prerequisite.start_date, 22, "UTC"),
                            remaining_minutes=60,
                            prerequisite_ids=("s23",),
                        ),
                    ),
                ),
                ("s23",),
                300,
            ),
            "A one-hour task due tonight now depends on a ten-hour task due "
            "next week; each fits alone and the fortnight has room for both, "
            "but the prerequisite cannot finish before tonight.",
        ),
        _stress_scenario(
            "dst_fall_evenings",
            fall,
            replace(
                fall,
                busy=tuple(
                    BusyInterval(
                        _local(
                            fall.start_date + timedelta(days=day), 19, fall.timezone
                        ),
                        _local(
                            fall.start_date + timedelta(days=day), 22, fall.timezone
                        ),
                    )
                    for day in range(14)
                ),
            ),
            "Every evening is lost in a week whose local clock falls back.",
        ),
        _stress_scenario(
            "dst_spring_cap",
            spring,
            _grow(spring, ("s00", "s01", "s02", "s03", "s04"), 120),
            "Early work grows across the spring-forward day under a 6-hour cap.",
        ),
        _stress_scenario(
            "dst_london_chains",
            london,
            _grow(london, ("s04", "s13", "s22"), 90),
            "Middle tasks of three chains grow in a week whose clock falls back.",
        ),
        _stress_scenario(
            "dst_sydney_deadlines",
            sydney,
            replace(
                sydney,
                tasks=tuple(
                    replace(task, due=task.due - timedelta(hours=12))
                    if index % 5 == 0
                    else task
                    for index, task in enumerate(sydney.tasks)
                ),
            ),
            "Every fifth deadline moves 12 hours earlier across spring forward.",
        ),
        _stress_scenario(
            "history_tonight",
            history,
            replace(
                history,
                tasks=(
                    Task("tonight", tonight, 330),
                    *history.tasks,
                ),
                completed_sessions=done,
                logged_work=(LoggedWork(first_day, 60),),
            ),
            "Two recorded hours and one logged hour use today's 8-hour cap, "
            "leaving five hours for the five and a half due tonight; the "
            "afternoon itself still has nine free hours.",
        ),
        _stress_scenario(
            "history_progress",
            progress,
            replace(
                progress,
                now=progress.now + timedelta(hours=1),
                tasks=(
                    replace(early, remaining_minutes=early.remaining_minutes - 90),
                    *progress.tasks[1:],
                ),
                completed_sessions=progress_done,
            ),
            "Recorded progress on the first task shrinks it mid-afternoon.",
        ),
    )
