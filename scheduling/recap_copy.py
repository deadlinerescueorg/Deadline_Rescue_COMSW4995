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

from .language import Lang
from .texts_recap import RECAP
from .wording import weekday_name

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


def plural(count: int, noun: str, lang: Lang = "en") -> str:
    """Return ``count`` and ``noun`` in the singular for 1, else the plural.

    ``noun`` is the English singular ("minute", "planned session"); it names
    the catalog's ``<noun>_one`` / ``<noun>_many`` templates, so Spanish gets
    its own words and agreement ("1 hora", "2 horas").
    """
    key = noun.replace(" ", "_") + ("_one" if count == 1 else "_many")
    return RECAP.text(lang, key, count=count)


def duration(minutes: int, lang: Lang = "en") -> str:
    """Say a length of time: "45 minutes", "9 hours" or "1 hour 30 minutes".

    In Spanish: "45 minutos", "9 horas" or "1 hora y 30 minutos".
    """
    hours, rest = divmod(minutes, 60)
    if hours == 0:
        return plural(rest, "minute", lang)
    if rest == 0:
        return plural(hours, "hour", lang)
    return RECAP.text(
        lang,
        "hours_and_minutes",
        hours=plural(hours, "hour", lang),
        minutes=plural(rest, "minute", lang),
    )


def slipped_note(missed: int, lang: Lang = "en") -> str | None:
    """A kind line for sessions that slipped, or None when none did."""
    if missed <= 0:
        return None
    if missed == 1:
        key = "slipped_one"
    elif missed <= FEW_SLIPPED:
        key = "slipped_few"
    else:
        key = "slipped_many"
    return RECAP.text(lang, key)


def compose(
    stats: WeekStats,
    comparison: Comparison | None,
    light_day: date | None,
    label: str | None = None,
    lang: Lang = "en",
) -> RecapText:
    """Write the recap sentences from the week's counts, in ``lang``.

    ``label`` names the week in the first sentence ("This week", "Last
    week"); it defaults to "this week" in ``lang``.
    """
    if label is None:
        label = RECAP.text(lang, "label_this")
    minutes, days, finished = stats.minutes, stats.days, stats.finished
    kept, partly, planned = stats.done, stats.partly, stats.planned
    deadlines_met, missed = stats.deadlines_met, stats.missed
    if minutes <= 0:
        # Nothing else is said: no counts, no comparison, no missed sessions.
        return {
            "message": RECAP.text(lang, "quiet_week"),
            "details": [],
            "note": None,
            "suggestion": _suggestion(light_day, lang),
        }
    message = RECAP.text(
        lang,
        "studied",
        label=label,
        time=duration(minutes, lang),
        days=plural(days, "day", lang),
    )
    if finished:
        message += RECAP.text(
            lang, "finished", assignments=plural(finished, "assignment", lang)
        )
    message += RECAP.text(lang, "progress")
    details: list[str] = []
    if kept or partly:
        details.append(
            RECAP.text(
                lang,
                "kept_partly" if partly else "kept",
                kept=kept,
                planned=plural(planned, "planned session", lang),
                partly=partly,
            )
        )
    if deadlines_met:
        details.append(
            RECAP.text(
                lang,
                "deadlines_met_one" if deadlines_met == 1 else "deadlines_met_many",
                deadlines=plural(deadlines_met, "deadline", lang),
            )
        )
    if comparison == "more":
        details.append(RECAP.text(lang, "more"))
    elif comparison == "similar":
        details.append(RECAP.text(lang, "similar"))
    return {
        "message": message,
        "details": details,
        "note": slipped_note(missed, lang),
        "suggestion": _suggestion(light_day, lang),
    }


def _suggestion(light_day: date | None, lang: Lang = "en") -> str | None:
    """One gentle suggestion about a lighter day next week, if there is one."""
    if light_day is None:
        return None
    return RECAP.text(lang, "lighter_day", day=weekday_name(lang, light_day.weekday()))
