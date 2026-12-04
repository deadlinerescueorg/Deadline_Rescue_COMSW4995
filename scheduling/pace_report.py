"""The pace report students and the chat agent read, and applying it.

Reading a report is free of side effects on estimates: it only records what
intake currently holds (so the first estimate of every task is remembered) and
computes optional suggestions. Applying a suggestion re-confirms the task
through the intake handler, which keeps its own checks. Every suggestion
carries the task's revision; applying is refused with 409 (``StaleTask``) when
the task, or the suggestion for it, has moved since the student saw it.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

from intake.api import (
    Confirmation,
    PlanningInputs,
    StaleTask,
    Task,
    confirm,
    planning_inputs,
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
    raised so the page can refresh and re-offer. The write itself repeats the
    revision check inside intake's transaction, so an edit landing between
    the check and the write is refused too (tasks written before it stay
    applied). Returns the ids changed, in the order given.
    """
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
    applied: list[str] = []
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
                "revision": revision,
            }
        )
        try:
            confirm(Confirmation(tasks=[task], timezone=row["timezone"]), owner)
        except StaleTask:
            raise StaleTask(STALE_SUGGESTION) from None
        except HTTPException:
            continue
        store.mark_pace_adjusted(owner, task_id)
        applied.append(task_id)
    return applied
