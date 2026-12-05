"""The words of the weekly recap: warm, factual and never shaming.

Rules the wording keeps, all covered by tests:

* A week without study is "a quiet week" with an open door, never a count of
  what was not done.
* Missed sessions are never listed or counted in the text. When some slipped
  there is one kind sentence saying that is normal and the plan already
  adjusted.
* Nothing is compared with last week unless it is encouraging or neutral, and
  the caller already withholds a discouraging comparison.
* At most one gentle suggestion.
"""

from dataclasses import dataclass
from datetime import date
from typing import Literal

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

Comparison = Literal["more", "similar"]

# Up to this many slipped sessions read as "a couple", beyond it as "some".
FEW_SLIPPED = 3
QUIET_WEEK = "A quiet week. Whenever you're ready, your plan is here."
WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


@dataclass(frozen=True)
class WeekStats:
    """Everything counted for one week (``done`` sessions are the kept ones)."""

    minutes: int
    days: int
    streak: int
    planned: int
    done: int
    partly: int
    missed: int
    finished: int
    deadlines_met: int


class RecapText(TypedDict):
    """The sentences of a recap."""

    message: str
    details: list[str]
    note: str | None
    suggestion: str | None


def plural(count: int, noun: str) -> str:
    """Return ``count`` and ``noun``, pluralised with an ``s`` unless it is 1."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def duration(minutes: int) -> str:
    """Say a length of time: "45 minutes", "9 hours" or "1 hour 30 minutes"."""
    hours, rest = divmod(minutes, 60)
    if hours == 0:
        return plural(rest, "minute")
    if rest == 0:
        return plural(hours, "hour")
    return f"{plural(hours, 'hour')} {plural(rest, 'minute')}"


def slipped_note(missed: int) -> str | None:
    """A kind line for sessions that slipped, or None when none did."""
    if missed <= 0:
        return None
    if missed == 1:
        subject = "A session"
    elif missed <= FEW_SLIPPED:
        subject = "A couple of sessions"
    else:
        subject = "Some sessions"
    return f"{subject} slipped — that's normal; your plan already adjusted."


def compose(
    stats: WeekStats,
    comparison: Comparison | None,
    light_day: date | None,
    label: str = "This week",
) -> RecapText:
    """Write the recap sentences from the week's counts.

    ``label`` names the week in the first sentence ("This week", "Last week").
    """
    minutes, days, finished = stats.minutes, stats.days, stats.finished
    kept, partly, planned = stats.done, stats.partly, stats.planned
    deadlines_met, missed = stats.deadlines_met, stats.missed
    if minutes <= 0:
        # Nothing else is said: no counts, no comparison, no missed sessions.
        return {
            "message": QUIET_WEEK,
            "details": [],
            "note": None,
            "suggestion": _suggestion(light_day),
        }
    message = f"{label} you studied {duration(minutes)} across {plural(days, 'day')}"
    if finished:
        message += f" and finished {plural(finished, 'assignment')}"
    message += ". That's real progress."
    details: list[str] = []
    if kept or partly:
        line = f"You kept {kept} of your {plural(planned, 'planned session')}"
        details.append(line + (f", with {partly} partly kept." if partly else "."))
    if deadlines_met:
        details.append(f"{plural(deadlines_met, 'deadline')} met.")
    if comparison == "more":
        details.append("That's more than last week.")
    elif comparison == "similar":
        details.append("About the same as last week, which is steady.")
    return {
        "message": message,
        "details": details,
        "note": slipped_note(missed),
        "suggestion": _suggestion(light_day),
    }


def _suggestion(light_day: date | None) -> str | None:
    """One gentle suggestion about a lighter day next week, if there is one."""
    if light_day is None:
        return None
    return f"Next week looks lighter on {WEEKDAYS[light_day.weekday()]}."
