"""The gentle weekly recap: what a student got done in one local week.

Everything here is read-only. :func:`compute_week` is pure arithmetic over
plain facts (work entries, check-ins, tasks, planned sessions) so the rules can
be tested without storage; :func:`build_recap` gathers the facts for one owner
and turns them into the response, with the wording from :mod:`recap_copy`.

Definitions (a "week" runs Monday to Sunday in the student's time zone):

* **Week bounds** are two local midnights converted to UTC, so a week that
  holds a daylight-saving change is 167 or 169 hours long and nothing is
  dropped or counted twice. An instant belongs to the week whose bounds
  contain it; its *day* is its local date.
* **Minutes studied** are the minutes of work entries recorded in the week
  (entries detached from a deleted task, whose ``task`` is empty, count too).
  A check-in made from the focus timer also stores the minutes the timer
  measured: its logged share is swapped for the measured one (bounded like
  pace learning, see ``pace.timed_minutes``) rather than added to it, so a
  timed session is never counted twice.
* **Days studied** are the distinct local days with any work entry; the
  **streak** is the longest run of consecutive such days within the week.
* **Sessions**: a session is a merged block of the latest approved plan that
  started in the week and has already ended, plus any session checked in
  during the week. ``done`` counts as kept, ``partly`` as partly kept and
  ``missed`` as neither; sessions nobody answered for are planned only.
* **Tasks finished** are tasks whose logged work reached their estimate and
  whose last work entry fell in the week. **Deadlines met** are those finished
  tasks that were due in the week and whose last work came before the due time.
* **Comparison** with the previous week is offered only when this week had at
  least as much study (within 10%), and never as a shortfall.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Required
from zoneinfo import ZoneInfo

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict, Unpack

from intake.api import database, planning_inputs

from .checkins import CheckIn, session_blocks, session_id_for
from .language import Lang
from .pace import timed_minutes
from .plan_store import PlanStore
from .recap_copy import Comparison, WeekStats, compose
from .texts_recap import RECAP

# This week counts as "similar" to last week within this fraction.
SIMILAR_BAND = 0.10
# A day is "lighter" when it plans at most this fraction of an average day.
LIGHT_DAY_FRACTION = 0.5


@dataclass(frozen=True)
class WorkFact:
    """One logged work entry; ``task_id`` is empty once its task was deleted."""

    task_id: str
    minutes: int
    recorded: datetime


@dataclass(frozen=True)
class TaskFact:
    """An assignment's due instant and estimate (both from intake)."""

    task_id: str
    due: datetime
    minutes: int


@dataclass(frozen=True)
class PlannedFact:
    """One planned session (merged block) of the approved plan."""

    session_id: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class WeekFacts:
    """Every fact a week is counted from, for all weeks of one owner."""

    work: Sequence[WorkFact]
    checkins: Sequence[CheckIn]
    tasks: Sequence[TaskFact]
    planned: Sequence[PlannedFact]
    now: datetime


class SessionCounts(TypedDict):
    """Planned sessions of the week by how they went."""

    planned: int
    done: int
    partly: int
    missed: int


class RecapComparison(TypedDict):
    """Last week's minutes and how this week compares (never a shortfall)."""

    last_week_minutes: int
    trend: str


class Recap(TypedDict):
    """The weekly recap as the UI shows it."""

    week_start: str
    week_end: str
    timezone: str
    quiet: bool
    minutes_studied: int
    days_studied: int
    longest_streak: int
    sessions: SessionCounts
    tasks_finished: int
    deadlines_met: int
    comparison: RecapComparison | None
    message: str
    details: list[str]
    note: str | None
    suggestion: str | None


def monday_of(day: date) -> date:
    """Return the Monday of the week containing ``day``."""
    return day - timedelta(days=day.weekday())


def week_bounds(monday: date, zone: ZoneInfo) -> tuple[datetime, datetime]:
    """Return the UTC instants of the week's first and next local midnights."""
    start = datetime.combine(monday, time(), zone).astimezone(UTC)
    end = datetime.combine(monday + timedelta(days=7), time(), zone).astimezone(UTC)
    return start, end


def longest_run(days: Iterable[date]) -> int:
    """Return the longest run of consecutive dates (0 for none)."""
    best = run = 0
    previous: date | None = None
    for day in sorted(set(days)):
        run = run + 1 if previous is not None and day - previous == timedelta(1) else 1
        best = max(best, run)
        previous = day
    return best


def compute_week(monday: date, zone: ZoneInfo, facts: WeekFacts) -> WeekStats:
    """Count one week's study, sessions and finished work (see module notes)."""
    work, checkins, tasks = facts.work, facts.checkins, facts.tasks
    start, end = week_bounds(monday, zone)

    def inside(instant: datetime) -> bool:
        return start <= instant < end

    entries = [w for w in work if w.minutes > 0 and inside(w.recorded)]
    minutes = sum(w.minutes for w in entries)
    for checkin in checkins:
        if checkin.actual_minutes is None or not inside(checkin.start):
            continue
        length = int((checkin.end - checkin.start).total_seconds() // 60)
        measured = timed_minutes(checkin.actual_minutes, length)
        minutes += measured - checkin.logged_minutes
    days = {w.recorded.astimezone(zone).date() for w in entries}

    # Sessions: ended planned blocks and every session checked in this week.
    outcomes = {c.session_id: c.outcome for c in checkins if inside(c.start)}
    for checkin in checkins:
        # The same session can be answered under several plan versions; the
        # kindest answer wins so a repeat never turns "done" into "missed".
        if inside(checkin.start) and checkin.outcome == "done":
            outcomes[checkin.session_id] = "done"
        elif (
            inside(checkin.start)
            and checkin.outcome == "partly"
            and outcomes.get(checkin.session_id) == "missed"
        ):
            outcomes[checkin.session_id] = "partly"
    sessions = {
        p.session_id for p in facts.planned if inside(p.start) and p.end <= facts.now
    }
    sessions |= set(outcomes)

    finished = deadlines = 0
    last_work: dict[str, datetime] = {}
    logged: dict[str, int] = {}
    for w in work:
        if w.task_id:
            logged[w.task_id] = logged.get(w.task_id, 0) + w.minutes
            last_work[w.task_id] = max(last_work.get(w.task_id, w.recorded), w.recorded)
    for task in tasks:
        done_at = last_work.get(task.task_id)
        if (
            done_at is None
            or logged[task.task_id] < task.minutes
            or not inside(done_at)
        ):
            continue
        finished += 1
        if inside(task.due) and done_at <= task.due:
            deadlines += 1

    return WeekStats(
        minutes=max(0, minutes),
        days=len(days),
        streak=longest_run(days),
        planned=len(sessions),
        done=sum(1 for o in outcomes.values() if o == "done"),
        partly=sum(1 for o in outcomes.values() if o == "partly"),
        missed=sum(1 for o in outcomes.values() if o == "missed"),
        finished=finished,
        deadlines_met=deadlines,
    )


def compare(this: int, last: int) -> Comparison | None:
    """Compare minutes with last week, or None when it would not be kind.

    Offered only when last week had study and this week is at least within
    ``SIMILAR_BAND`` of it: "more" above the band, "similar" inside it.
    """
    if last <= 0:
        return None
    if this > last * (1 + SIMILAR_BAND):
        return "more"
    if this >= last * (1 - SIMILAR_BAND):
        return "similar"
    return None


def lighter_day(
    monday: date, zone: ZoneInfo, plan: Sequence[PlannedFact]
) -> date | None:
    """Return the lightest planned day of the week, when it is clearly lighter.

    The week must have planned study; the day qualifies when it plans at most
    ``LIGHT_DAY_FRACTION`` of an average day. The earliest such day wins ties.
    """
    per_day = {monday + timedelta(days=n): 0 for n in range(7)}
    for block in plan:
        local = block.start.astimezone(zone).date()
        if local in per_day:
            per_day[local] += int((block.end - block.start).total_seconds() // 60)
    total = sum(per_day.values())
    if total <= 0:
        return None
    day = min(per_day, key=lambda d: (per_day[d], d))
    return day if per_day[day] <= total / 7 * LIGHT_DAY_FRACTION else None


def resolve_zone(
    owner: str, store: PlanStore, requested: str | None
) -> tuple[ZoneInfo, str]:
    """Pick the student's zone: the request, else the plan's, else a calendar's.

    Raises:
        KeyError, ValueError or OSError: when ``requested`` is not a known
            IANA zone.
    """
    if requested:
        return ZoneInfo(requested), requested
    plan = store.latest_approved(owner)
    names = [plan.request.timezone] if plan else []
    names += [c["timezone"] for c in planning_inputs(owner)["calendars"]]
    for name in names:
        try:
            return ZoneInfo(name), name
        except (KeyError, ValueError, OSError):
            continue
    return ZoneInfo("UTC"), "UTC"


def _instant(text: str) -> datetime | None:
    """Parse a stored ISO instant as UTC, or None when it is unreadable."""
    try:
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _load_work(owner: str) -> tuple[list[WorkFact], list[TaskFact]]:
    """Read this owner's work entries and assignments from intake."""
    with database() as db:
        work_rows = db.execute(
            "SELECT task, minutes, recorded FROM intake_work WHERE owner=?", (owner,)
        ).fetchall()
        task_rows = db.execute(
            "SELECT id, due, minutes FROM intake_tasks WHERE owner=?", (owner,)
        ).fetchall()
    work = []
    for task, minutes, recorded in work_rows:
        at = _instant(recorded)
        if at is not None:
            work.append(WorkFact(task or "", int(minutes), at))
    tasks = []
    for task_id, due, minutes in task_rows:
        at = _instant(due)
        if at is not None:
            tasks.append(TaskFact(task_id, at, int(minutes)))
    return work, tasks


class RecapOptions(TypedDict, total=False):
    """Keyword options of :func:`build_recap`."""

    now: Required[datetime]
    week: date | None
    timezone: str | None
    lang: Lang


def build_recap(owner: str, store: PlanStore, **options: Unpack[RecapOptions]) -> Recap:
    """Build the recap of the week containing ``week`` (default: today's week).

    Keyword options: ``now`` (required, the current instant), ``week`` (any
    date in the wanted week), ``timezone`` (an IANA zone name; default: the
    plan's) and ``lang`` (the language of the sentences, including the week
    label; default English).

    Raises:
        ValueError: when ``timezone`` is not a known IANA zone.
    """
    now = options["now"]
    week = options.get("week")
    timezone = options.get("timezone")
    lang = options.get("lang", "en")
    zone, zone_name = resolve_zone(owner, store, timezone)
    monday = monday_of(week or now.astimezone(zone).date())
    work, tasks = _load_work(owner)
    checkins = store.owner_checkins(owner)
    plan = store.latest_approved(owner)
    planned = (
        [
            PlannedFact(session_id_for(b.task_id, b.start), b.start, b.end)
            for b in session_blocks(plan.sessions)
        ]
        if plan
        else []
    )
    facts = WeekFacts(work, checkins, tasks, planned, now)
    this = compute_week(monday, zone, facts)
    last = compute_week(monday - timedelta(days=7), zone, facts)
    current = monday_of(now.astimezone(zone).date())
    # A hint about next week only suits the week that is under way.
    light = (
        lighter_day(monday + timedelta(days=7), zone, planned)
        if monday == current
        else None
    )
    label_key = {0: "label_this", -7: "label_last"}.get(
        (monday - current).days, "label_other"
    )
    comparison = compare(this.minutes, last.minutes)
    text = compose(this, comparison, light, RECAP.text(lang, label_key), lang)
    return {
        "week_start": monday.isoformat(),
        "week_end": (monday + timedelta(days=6)).isoformat(),
        "timezone": zone_name,
        "quiet": this.minutes == 0,
        "minutes_studied": this.minutes,
        "days_studied": this.days,
        "longest_streak": this.streak,
        "sessions": {
            "planned": this.planned,
            "done": this.done,
            "partly": this.partly,
            "missed": this.missed,
        },
        "tasks_finished": this.finished,
        "deadlines_met": this.deadlines_met,
        "comparison": (
            {"last_week_minutes": last.minutes, "trend": comparison}
            if comparison
            else None
        ),
        "message": text["message"],
        "details": text["details"],
        "note": text["note"],
        "suggestion": text["suggestion"],
    }
