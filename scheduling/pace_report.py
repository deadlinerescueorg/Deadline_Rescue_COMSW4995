"""The pace report students and the chat agent read, and applying it.

Reading a report is free of side effects on estimates: it only records what
intake currently holds and computes optional suggestions (first estimates are
remembered when a task is saved, see ``scheduling.api``, and again here for
tasks saved some other way). Applying a suggestion re-confirms the task
through the intake handler, which keeps its own checks, after flagging it in
the plan store so a crash between the two writes errs on the safe side. Every suggestion
carries the task's revision; applying is refused with 409 (``StaleTask``) when
the task, or the suggestion for it, has moved since the student saw it.
"""

import sqlite3
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

from intake.api import (
    PlanningInputs,
    StaleTask,
    Task,
    planning_inputs,
    save_tasks,
)

from .pace import (
    MIN_FINISHED,
    ROUND_TO,
    Basis,
    Pace,
    estimate_pace,
    ratio_for,
    scaled_total,
)
from .plan_store import PaceTask, PlanStore

STALE_SUGGESTION = "This task changed since you looked. Here's the updated suggestion."
# Applies of one workspace run one at a time (striped by owner, so the locks
# stay few): a second apply then sees the first one's flags and is refused,
# instead of racing it and clearing them when its own save loses.
_APPLY_LOCKS = tuple(threading.Lock() for _ in range(64))


class Suggestion(TypedDict):
    """One optional change to a task's estimate."""

    task_id: str
    title: str
    course: str
    from_minutes: int
    to_minutes: int
    revision: int
    ratio: float
    percent: int
    basis: Basis
    message: str


class PaceReport(TypedDict):
    """Everything the UI and the agent show about pace."""

    ready: bool
    finished_tasks: int
    needed: int
    ratio: float | None
    message: str
    suggestions: list[Suggestion]


def _percent(ratio: float) -> int:
    """Signed percentage difference from 1.0, in steps of ``ROUND_TO``."""
    return round((ratio - 1) * 100 / ROUND_TO) * ROUND_TO


def _sentence(percent: int, course: str, basis: Basis) -> str:
    """A calm one-line suggestion, never framed as a shortcoming."""
    amount = f"{abs(percent)}% {'more' if percent > 0 else 'less'} time"
    where = f"on {course} work" if basis == "course" else "on your assignments"
    return (
        f"You've tended to need about {amount} than estimated {where}. Plan with that?"
    )


def pace_tasks(inputs: PlanningInputs) -> list[PaceTask]:
    """Read each saved task's estimate and logged minutes from intake."""
    return [
        PaceTask(
            t["id"],
            t["course"],
            int(t["estimated_minutes"]),
            int(t["completed_minutes"]),
        )
        for t in inputs["tasks"]
    ]


def build_report(owner: str, store: PlanStore) -> PaceReport:
    """Learn the pace and list suggestions for tasks with time left."""
    store.sync_pace(owner, pace_tasks(planning_inputs(owner)))
    pace = estimate_pace(store.pace_samples(owner))
    suggestions = _suggestions(owner, store, pace)
    if pace.ratio is None:
        message = (
            "Once you have finished a few assignments, Deadline Rescue can "
            "offer to fit your plan to how you really work."
        )
    elif suggestions:
        message = "Based on your finished work, a few estimates could use more room."
    else:
        message = "Your estimates are lining up well with how you work."
    return {
        "ready": pace.ratio is not None,
        "finished_tasks": pace.finished,
        "needed": MIN_FINISHED,
        "ratio": None if pace.ratio is None else round(pace.ratio, 3),
        "message": message,
        "suggestions": suggestions,
    }


def _suggestions(owner: str, store: PlanStore, pace: Pace) -> list[Suggestion]:
    adjusted = store.pace_adjusted(owner)
    found: list[Suggestion] = []
    for task in planning_inputs(owner)["tasks"]:
        learned = ratio_for(pace, task["course"])
        remaining = int(task["minutes"])
        if learned is None or remaining <= 0 or task["id"] in adjusted:
            continue
        ratio, basis = learned
        percent = _percent(ratio)
        completed = int(task["completed_minutes"])
        total = scaled_total(completed, remaining, ratio)
        if percent == 0 or total == task["estimated_minutes"]:
            continue
        found.append(
            {
                "task_id": task["id"],
                "title": task["title"],
                "course": task["course"],
                "from_minutes": int(task["estimated_minutes"]),
                "to_minutes": total,
                "revision": int(task["revision"]),
                "ratio": round(ratio, 3),
                "percent": percent,
                "basis": basis,
                "message": _sentence(percent, task["course"], basis),
            }
        )
    return found


def apply_suggestions(
    owner: str, store: PlanStore, wanted: dict[str, tuple[int, int, int]]
) -> list[str]:
    """Apply the suggestion the student saw for each task, or refuse (409).

    ``wanted`` maps task ids to the (current estimate, suggested estimate,
    revision) the student saw. If any task has since been edited, deleted or
    given a different suggestion, nothing is written and ``StaleTask`` is
    raised so the page can refresh and re-offer. All the writes go through one
    intake transaction that repeats the revision check, so an edit landing
    between the check and the write rejects the whole batch with nothing
    applied. Returns the ids changed, in the order given.
    """
    with _APPLY_LOCKS[hash(owner) % len(_APPLY_LOCKS)]:
        return _apply(owner, store, wanted)


def _apply(
    owner: str, store: PlanStore, wanted: dict[str, tuple[int, int, int]]
) -> list[str]:
    """Check, flag and save one batch (see :func:`apply_suggestions`)."""
    report = build_report(owner, store)
    by_id = {s["task_id"]: s for s in report["suggestions"]}
    saved = {t["id"]: t for t in planning_inputs(owner)["tasks"]}
    for task_id, (seen, offered, revision) in wanted.items():
        suggestion = by_id.get(task_id)
        if (
            suggestion is None
            or task_id not in saved
            or saved[task_id]["revision"] != revision
            or suggestion["from_minutes"] != seen
            or suggestion["to_minutes"] != offered
        ):
            raise StaleTask(STALE_SUGGESTION)
    items: list[tuple[Task, str]] = []
    for task_id, (_, _, revision) in wanted.items():
        row = saved[task_id]
        zone = ZoneInfo(row["timezone"])
        due = datetime.fromisoformat(row["due"]).astimezone(zone).replace(tzinfo=None)
        task = Task.model_validate(
            {
                "id": task_id,
                "title": row["title"],
                "course": row["course"],
                "due": due,
                "minutes": by_id[task_id]["to_minutes"],
                "priority": row["priority"],
                "source": row["source"],
                "page": row["page"],
                "excerpt": row["excerpt"],
                "document": row["document"],
                "revision": revision,
            }
        )
        items.append((task, row["timezone"]))
    applied = list(wanted)
    # Flag first: the flag and the estimate live in different databases, and
    # a crash between the two writes must never leave a scaled estimate
    # unflagged (it would be offered again and counted as its own sample).
    # A crash after flagging only loses one suggestion and one sample.
    store.mark_pace_adjusted(owner, applied)
    try:
        save_tasks(owner, items)
    except BaseException as error:
        # Nothing of this batch was written. Unflag only tasks still at the
        # revision the student saw, so they are offered again as before; a
        # task another writer changed meanwhile (perhaps another apply in
        # another process, which flagged it too) keeps its flag.
        _unflag_unchanged(owner, store, wanted)
        if isinstance(error, StaleTask):
            raise StaleTask(STALE_SUGGESTION) from None
        raise
    return applied


def _unflag_unchanged(
    owner: str, store: PlanStore, wanted: dict[str, tuple[int, int, int]]
) -> None:
    """Clear the pace flag of each wanted task intake still holds unchanged.

    Best effort: if either store cannot be read or written, the flags stay
    set, which only withholds one suggestion and one sample.
    """
    try:
        revisions = {t["id"]: t["revision"] for t in planning_inputs(owner)["tasks"]}
        unchanged = [
            task_id
            for task_id, (_, _, revision) in wanted.items()
            if revisions.get(task_id) == revision
        ]
        store.mark_pace_adjusted(owner, unchanged, adjusted=False)
    except sqlite3.Error:
        return
