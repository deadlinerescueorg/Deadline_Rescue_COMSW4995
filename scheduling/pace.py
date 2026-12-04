"""Learn how a student's real pace compares with their estimates.

The estimate is deliberately plain so it can be explained in one sentence: the
average of ``actual / estimated`` minutes over finished tasks, pulled toward
1.0 ("the estimates were right") by ``PRIOR_WEIGHT`` imaginary tasks so a few
samples cannot swing it, then clamped to ``[MIN_RATIO, MAX_RATIO]``. Nothing is
suggested before ``MIN_FINISHED`` tasks are finished. A course gets its own
ratio only once it has that many finished tasks itself, and that ratio is
shrunk toward the whole-student one rather than toward 1.0.

The module is pure: no storage and no solver. Callers decide what to do with
a ratio, and the planner is never told about it unless the student accepts a
suggestion, which simply edits an estimate.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

MIN_FINISHED = 3
PRIOR_WEIGHT = 3.0
MIN_RATIO = 0.5
MAX_RATIO = 2.0
ROUND_TO = 5
MAX_ESTIMATE = 20_160

Basis = Literal["course", "all"]


@dataclass(frozen=True)
class PaceSample:
    """One finished task: its first estimate and the minutes it took."""

    course: str
    estimated: int
    actual: int


@dataclass(frozen=True)
class Pace:
    """What was learned: the number of usable samples and the ratios."""

    finished: int
    ratio: float | None = None
    by_course: dict[str, float] = field(default_factory=dict)


def _clamp(value: float) -> float:
    return min(MAX_RATIO, max(MIN_RATIO, value))


def _shrunk(ratios: list[float], prior: float) -> float:
    """Mean of ``ratios`` pulled toward ``prior`` by ``PRIOR_WEIGHT`` tasks."""
    return _clamp((sum(ratios) + PRIOR_WEIGHT * prior) / (len(ratios) + PRIOR_WEIGHT))


def estimate_pace(samples: list[PaceSample]) -> Pace:
    """Estimate the student's pace from finished tasks.

    Samples with a non-positive estimate or actual are ignored. With fewer
    than ``MIN_FINISHED`` usable samples there is no ratio at all.
    """
    usable = [s for s in samples if s.estimated > 0 and s.actual > 0]
    if len(usable) < MIN_FINISHED:
        return Pace(finished=len(usable))
    overall = _shrunk([s.actual / s.estimated for s in usable], 1.0)
    grouped: dict[str, list[float]] = defaultdict(list)
    for sample in usable:
        grouped[sample.course].append(sample.actual / sample.estimated)
    courses = {
        course: _shrunk(ratios, overall)
        for course, ratios in grouped.items()
        if len(ratios) >= MIN_FINISHED
    }
    return Pace(finished=len(usable), ratio=overall, by_course=courses)


def ratio_for(pace: Pace, course: str) -> tuple[float, Basis] | None:
    """Return the ratio to use for ``course`` and where it came from."""
    if pace.ratio is None:
        return None
    if course in pace.by_course:
        return pace.by_course[course], "course"
    return pace.ratio, "all"


def scaled_total(completed: int, remaining: int, ratio: float) -> int:
    """Return a new total estimate: logged minutes plus scaled remaining time.

    Finished work stays as it was; only the remaining minutes are scaled and
    rounded to the nearest ``ROUND_TO`` but never moved against the direction
    of ``ratio``. The total never exceeds the limit the
    intake API accepts.
    """
    step = ROUND_TO
    scaled = max(step, round(remaining * ratio / step) * step)
    # Rounding must never turn "more time" into less, or the reverse.
    scaled = max(scaled, remaining) if ratio >= 1 else min(scaled, remaining)
    return min(MAX_ESTIMATE, completed + scaled)
