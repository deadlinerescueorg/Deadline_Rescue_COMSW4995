"""Export a validated, explicitly approved plan version as iCalendar."""

import json
from dataclasses import dataclass
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from icalendar import Calendar, Event

from .models import ScheduleRequest, Session, as_utc
from .validation import validate_schedule

_SUMMARY_CONTROLS = dict.fromkeys((*range(32), 127), " ")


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


def export_plan_ics(plan: StoredPlanVersion, *, owner: str, version_id: str) -> bytes:
    """Return every block of the authorized snapshot as calendar events.

    Blocks that have already passed are exported too, so the calendar shows
    the whole approved plan, including history.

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

    approval_time = as_utc(plan.approved_at)
    titles = dict(plan.titles)
    calendar = Calendar()
    calendar.add("prodid", "-//Deadline Rescue//Study Schedule//EN")
    calendar.add("version", "2.0")
    for session in sorted(plan.sessions, key=lambda item: as_utc(item.start)):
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
        event.add("summary", title or "Study session")
        calendar.add_component(event)
    return bytes(calendar.to_ical())
