"""Spaced review for exams: how an exam's study time is spread over days.

Studying for an exam in several shorter sessions on different days helps
it stick better than one long block the night before. For each exam or quiz
(``Task.kind``) the solver picks a review pattern before it plans:

* **Review days.** Of the local days before the exam that have free daytime
  (``available``), it picks ``k`` spread evenly from the first to the last:
  at least ``MIN_REVIEW_DAYS``, one more for every ``SESSION_BLOCKS`` blocks
  of review beyond that, but never more days than blocks or free days.
* **Daily share.** No day should hold more than ``MAX_DAY_SHARE`` (40%) of
  the exam's review, so review that fits always spans three or more days.
  Each review day aims for an even share (``even``).
* **Light last day.** For an exam due inside the window, the last review
  day is a short "light review" of about a sixth of the time (``light_cap``).

All of this is soft. Each local day's count of the exam's blocks has a
convex cost (:class:`DayRule`): nothing up to the even share on a review day,
``EVEN_COST`` per block above it, ``OVER_CAP_COST`` per block past the daily
share (or past the light cap on the last day), and ``OFF_PATTERN_COST`` per
block on a day that is not a review day. Costs are in the solver's waiting
units (one per hour of waiting), and each step is more than the 24 hours a
block can wait within one day, so the pattern always beats the time of day.
A block's time of day and spacing cost add up to less than ``SPACING_SPAN``,
under the solver's whole waiting range, so spacing ranks with waiting; with
exams the solver grows its waiting span (and every tier above it) per exam,
so no exchange of blocks can buy spacing with a heavier day, a missed head
start, night or rest time (see ``scheduling.solver``). Hard rules (deadlines, busy
and rest time, daily limits, prerequisites) are never traded for spacing,
and the validator never rejects a plan for it; :func:`exam_spacing` reports
how well a plan spreads each exam, as advice.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from math import ceil
from zoneinfo import ZoneInfo

from .models import BLOCK_MINUTES, ScheduleRequest, Session

# No day should hold more than two fifths of an exam's review.
MAX_DAY_SHARE = (2, 5)
# The last review day before an exam is light: about a sixth of the review.
LIGHT_SHARE = (1, 6)
# Review that fits is spread over at least three days...
MIN_REVIEW_DAYS = 3
# ...and one more day for every two hours (four blocks) beyond that.
SESSION_BLOCKS = 4
# Soft costs, in waiting units (one per hour). Each step exceeds the 23
# hours (24 on a fall-back day) a block can move within one local day, so a
# block above the even share beats any time of day, an off-pattern day is
# worse than a review day above its even share, and a day past its share is
# worse than an off-pattern day.
EVEN_COST = 48
OFF_PATTERN_COST = 2 * EVEN_COST
OVER_CAP_COST = 4 * EVEN_COST
# Most a block's own spacing cost and time of day can add: an off-pattern
# block past the daily share, at the latest hour of a 25-hour day.
SPACING_SPAN = 24 + OFF_PATTERN_COST + OVER_CAP_COST


def _share(blocks: int, share: tuple[int, int]) -> int:
    """Return ``share`` of ``blocks``, rounded up, and at least one block."""
    numerator, denominator = share
    return max(1, -(-blocks * numerator // denominator))


@dataclass(frozen=True)
class DayRule:
    """The soft cost of placing ``count`` of an exam's blocks on one local day.

    ``cost(count) = base * count + sum(step * max(0, count - threshold))``
    over ``steps``. Every step is positive, so each further block costs at
    least as much as the one before (the cost is convex), which lets a
    min-cost flow model it with parallel arcs and CP-SAT with one overload
    variable per step.
    """

    base: int
    steps: tuple[tuple[int, int], ...]

    def cost(self, count: int) -> int:
        """Return the cost of ``count`` blocks on the day."""
        return self.base * count + sum(
            step * max(0, count - threshold) for threshold, step in self.steps
        )

    def segments(self, available: int) -> Iterable[tuple[int, int]]:
        """Yield (capacity, marginal cost) runs covering ``available`` blocks.

        Runs come in rising marginal cost, as a flow's parallel arcs need.
        """
        edges = sorted({0, available, *(t for t, _ in self.steps if t < available)})
        for low, high in pairwise(edges):
            marginal = self.base + sum(s for t, s in self.steps if t <= low)
            yield high - low, marginal


@dataclass(frozen=True)
class SpacingPlan:
    """One exam's review pattern (see the module docstring).

    ``available`` are the day offsets with free daytime before the exam,
    ``review_days`` the ones picked, evenly spread, and ``light_day`` the
    last review day when it is a light one (exams due inside the window
    only, and only when there are two or more review days).
    """

    blocks: int
    available: tuple[int, ...]
    review_days: tuple[int, ...]
    light_day: int | None
    day_cap: int
    light_cap: int
    even: int

    def rule(self, day: int) -> DayRule:
        """Return the soft cost of the exam's blocks on one local day."""
        if day == self.light_day:
            return DayRule(0, ((self.light_cap, OVER_CAP_COST),))
        if day in self.review_days:
            steps = [(self.even, EVEN_COST)]
            if self.day_cap > self.even:
                steps.append((self.day_cap, OVER_CAP_COST - EVEN_COST))
            else:
                steps = [(self.day_cap, OVER_CAP_COST)]
            return DayRule(0, tuple(steps))
        return DayRule(OFF_PATTERN_COST, ((self.day_cap, OVER_CAP_COST),))


def plan_spacing(
    blocks: int, available: Sequence[int], *, light_last: bool
) -> SpacingPlan | None:
    """Pick an exam's review days and daily shares, or None with nothing to plan.

    ``available`` must be ascending day offsets. ``light_last`` makes the
    last review day light (an exam due inside the window).
    """
    if blocks <= 0 or not available:
        return None
    count = len(available)
    wanted = max(MIN_REVIEW_DAYS, ceil(blocks / SESSION_BLOCKS))
    days = min(count, blocks, wanted)
    if days == 1:
        # One block or one free day: review on the last free day.
        picked = [count - 1]
    else:
        # Evenly spread from the first free day to the last, rounding half up.
        picked = [
            (2 * step * (count - 1) + days - 1) // (2 * (days - 1))
            for step in range(days)
        ]
    review_days = tuple(available[index] for index in picked)
    day_cap = _share(blocks, MAX_DAY_SHARE)
    return SpacingPlan(
        blocks,
        tuple(available),
        review_days,
        review_days[-1] if light_last and days > 1 else None,
        day_cap,
        _share(blocks, LIGHT_SHARE),
        min(day_cap, -(-blocks // days)),
    )


@dataclass(frozen=True)
class ExamSpacing:
    """How a plan spreads one exam's review (advice, never a violation).

    ``days`` are the local dates holding its review, in order, and
    ``day_minutes`` the review on each. ``max_day_share`` is the largest
    day's share of the planned review (0 with none planned). ``spread`` holds
    when the review spans at least ``MIN_REVIEW_DAYS`` days (or one per block
    for shorter review) and no day holds more than ``MAX_DAY_SHARE``.
    """

    task_id: str
    planned_minutes: int
    days: tuple[date, ...]
    day_minutes: tuple[int, ...]
    max_day_share: float
    spread: bool


def exam_spacing(
    request: ScheduleRequest, sessions: Sequence[Session]
) -> tuple[ExamSpacing, ...]:
    """Report how each exam's planned review is spread, in task order.

    Each session counts on the local date (in the request's zone) where it
    starts. Only exams with remaining work are reported.
    """
    zone = ZoneInfo(request.timezone)
    reports: list[ExamSpacing] = []
    for task in request.tasks:
        if not task.is_exam or not task.required_blocks:
            continue
        per_day: dict[date, int] = {}
        for session in sessions:
            if session.task_id != task.id:
                continue
            length = int((session.end - session.start).total_seconds()) // 60
            day = session.start.astimezone(zone).date()
            per_day[day] = per_day.get(day, 0) + length
        days = tuple(sorted(per_day))
        minutes = tuple(per_day[day] for day in days)
        total = sum(minutes)
        blocks = -(-total // BLOCK_MINUTES)
        largest = max(minutes, default=0)
        spread = (
            total > 0
            and len(days) >= min(MIN_REVIEW_DAYS, blocks)
            and largest <= _share(blocks, MAX_DAY_SHARE) * BLOCK_MINUTES
        )
        reports.append(
            ExamSpacing(
                task.id,
                total,
                days,
                minutes,
                round(largest / total, 3) if total else 0.0,
                spread,
            )
        )
    return tuple(reports)
