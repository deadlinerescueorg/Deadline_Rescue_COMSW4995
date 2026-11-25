"""Fixed two-turn planning scenarios with independently constructed gold labels."""

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from .models import (
    BLOCK,
    BLOCK_MINUTES,
    BusyInterval,
    ScheduleRequest,
    Session,
    Task,
    TimeInterval,
)

Split = Literal["development", "held_out"]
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

    @property
    def case_id(self) -> str:
        """Stable identifier used in benchmark output."""
        return f"{self.family}-{self.variant + 1:02}"

    @property
    def split(self) -> Split:
        """The reserved partition determined before any solver run."""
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
