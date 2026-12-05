"""Export a validated, explicitly approved plan version as iCalendar."""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from icalendar import Alarm, Calendar, Event

from .checkins import session_blocks
from .language import DEFAULT, Lang
from .models import ScheduleRequest, Session, as_utc
from .reminders import DEFAULT_REMINDER_MINUTES, check_reminder_minutes
from .texts_calendar import CALENDAR
from .validation import validate_schedule

_SUMMARY_CONTROLS = dict.fromkeys((*range(32), 127), " ")
_PRODID = "-//Deadline Rescue//Study Schedule//EN"
# How often a subscribed calendar app is asked to poll the feed. Apps treat it
# as a hint (Google Calendar ignores it and polls on its own, slower schedule).
FEED_REFRESH = timedelta(hours=1)


@dataclass(frozen=True)
class StoredPlanVersion:
    """A version snapshot and approval obtained from server-side storage.

    ``triage`` marks a plan that deliberately leaves some work unplanned; it
    is validated as a partial plan. Snapshots saved before triage existed
    decode as complete plans.
    """

    owner: str
    version_id: str
    request: ScheduleRequest
    sessions: tuple[Session, ...]
    titles: tuple[tuple[str, str], ...] = ()
    approved_at: datetime | None = None
    input_revision: str | None = None
    triage: bool = False


def export_plan_ics(
    plan: StoredPlanVersion,
    *,
    owner: str,
    version_id: str,
    reminder_minutes: int = DEFAULT_REMINDER_MINUTES,
    lang: Lang = DEFAULT,
) -> bytes:
    """Return every session of the authorized snapshot as calendar events.

    Each event gets a display alarm ``reminder_minutes`` before it starts
    (0 means none); see :mod:`scheduling.reminders`. The text the server
    writes is in ``lang``; UIDs are the same in every language.

    Back-to-back 30-minute blocks of one task are merged into one event, as
    in the UI. Sessions that have already passed are exported too, so the
    calendar shows the whole approved plan, including history.

    The caller supplies the authenticated owner and the stored version record.
    The approval timestamp comes from the explicit approval of that version.
    """
    if (
        not owner
        or not version_id
        or (owner, version_id) != (plan.owner, plan.version_id)
    ):
        raise PermissionError("The requested plan version is unavailable.")
    if plan.approved_at is None:
        raise PermissionError("Approve this plan version before exporting.")
    if validate_schedule(plan.request, plan.sessions, partial=plan.triage):
        raise ValueError("The approved plan failed independent validation.")
    if not plan.sessions:
        raise ValueError("The approved plan has no study sessions.")
    return _calendar_bytes(plan, owner, reminder_minutes=reminder_minutes, lang=lang)


def export_feed_ics(
    plan: StoredPlanVersion | None,
    *,
    owner: str,
    reminder_minutes: int = DEFAULT_REMINDER_MINUTES,
    lang: Lang = DEFAULT,
) -> bytes:
    """Return the calendar a subscription serves for ``owner``'s latest approval.

    The events and their stable UIDs are exactly those of
    :func:`export_plan_ics`. With no approved plan, or one with no sessions,
    the feed is a valid empty calendar, so a student can subscribe before the
    first approval and events appear once a plan is approved. The feed also
    advertises an hourly refresh (``REFRESH-INTERVAL`` and the older
    ``X-PUBLISHED-TTL``) and a calendar name. It carries no other data. Only
    the titles and times of ``plan`` are used, never drafts.

    Raises:
        ValueError: The approved plan no longer passes independent validation;
            the caller should answer with an error so subscribers keep what they
            already have rather than receive an empty calendar.
    """
    if plan is not None:
        if plan.owner != owner or plan.approved_at is None:
            raise PermissionError("Only an approved plan of this owner can be served.")
        if validate_schedule(plan.request, plan.sessions, partial=plan.triage):
            raise ValueError("The approved plan failed independent validation.")
    return _calendar_bytes(
        plan, owner, feed=True, reminder_minutes=reminder_minutes, lang=lang
    )


def _alarm(title: str, minutes: int, lang: Lang = DEFAULT) -> Alarm:
    """A display alarm ``minutes`` before an event, naming only its title.

    The sentence is written in ``lang``.

    The text reuses the event's already-sanitized summary title, so a reminder
    never shows more than the event does. Escaping and line folding are done
    by the iCalendar writer.
    """
    alarm = Alarm()
    alarm.add("action", "DISPLAY")
    unit = CALENDAR.text(lang, "unit_one" if minutes == 1 else "unit_other")
    alarm.add(
        "description",
        CALENDAR.text(
            lang,
            "alarm_titled" if title else "alarm_untitled",
            title=title,
            minutes=minutes,
            unit=unit,
        ),
    )
    alarm.add("trigger", timedelta(minutes=-minutes))
    return alarm


def _calendar_bytes(
    plan: StoredPlanVersion | None,
    owner: str,
    *,
    feed: bool = False,
    reminder_minutes: int = DEFAULT_REMINDER_MINUTES,
    lang: Lang = DEFAULT,
) -> bytes:
    """Render ``plan``'s blocks (none when ``plan`` is None) as iCalendar.

    ``lang`` words the text the server writes (calendar name, untitled event,
    reminder). Event UIDs never depend on it.
    """
    check_reminder_minutes(reminder_minutes)
    calendar = Calendar()
    calendar.add("prodid", _PRODID)
    calendar.add("version", "2.0")
    if feed:
        calendar.add("x-wr-calname", CALENDAR.text(lang, "calendar_name"))
        calendar.add("refresh-interval", FEED_REFRESH, parameters={"VALUE": "DURATION"})
        calendar.add("x-published-ttl", "PT1H")
    if plan is None or plan.approved_at is None:
        return bytes(calendar.to_ical())
    approval_time = as_utc(plan.approved_at)
    titles = dict(plan.titles)
    for session in session_blocks(plan.sessions):
        start = as_utc(session.start)
        event = Event()
        uid_key = json.dumps(
            ["deadline-rescue", owner, session.task_id, start.isoformat()]
        )
        event.add("uid", str(uuid5(NAMESPACE_URL, uid_key)))
        event.add("dtstamp", approval_time)
        event.add("dtstart", start)
        event.add("dtend", as_utc(session.end))
        title = " ".join(
            titles.get(session.task_id, "").translate(_SUMMARY_CONTROLS).split()
        )
        event.add("summary", title or CALENDAR.text(lang, "event_untitled"))
        if reminder_minutes:
            event.add_component(_alarm(title, reminder_minutes, lang))
        calendar.add_component(event)
    return bytes(calendar.to_ical())
