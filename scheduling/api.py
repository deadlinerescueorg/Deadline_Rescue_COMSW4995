"""Generate, revise, approve, and export workspace schedule versions."""

import json
import os
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Annotated, cast

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict

from intake.api import Owner, PlanningInputs, PlanVersion, Short, planning_inputs
from intake.api import Session as HistorySession
from intake.api import app as intake_app

from .export import StoredPlanVersion, export_plan_ics
from .intake_adapter import IntakeScheduleRequest, request_from_intake
from .models import Session
from .plan_store import PlanStore
from .replan import PlanDiff, ReplanResult, replan_schedule
from .solver import SolveResult, SolveStatus, solve_schedule
from .validation import validate_schedule

router = APIRouter(prefix="/api/scheduling")


class PreviewRequest(BaseModel):
    """Calendar anchor and time zone selected for the draft."""

    model_config = ConfigDict(extra="forbid")
    start_date: date
    timezone: Short


@dataclass(frozen=True)
class SchedulePreview:
    """A solver outcome with the calendar fields needed to display the draft."""

    start_date: date
    timezone: str
    result: SolveResult
    excluded_task_ids: tuple[str, ...]
    version_id: str | None
    changes: PlanDiff | None = None
    history_entry: PlanVersion | None = None


@dataclass(frozen=True)
class ApprovalReceipt:
    """Server-recorded approval for one immutable version."""

    version_id: str
    approved_at: datetime


@dataclass(frozen=True)
class ApprovedSchedule:
    """An approved snapshot and its freshness against the current workspace."""

    version_id: str
    approved_at: datetime
    start_date: date
    timezone: str
    sessions: tuple[Session, ...]
    titles: dict[str, str]
    inputs_changed: bool


@dataclass(frozen=True)
class LatestApproval:
    """The most recent approval, if the workspace has one."""

    plan: ApprovedSchedule | None


def planning_time() -> datetime:
    """Provide the server's current time as the earliest possible start."""
    return datetime.now(UTC)


def plan_store() -> PlanStore:
    """Open the scheduling sidecar selected for this app."""
    return PlanStore(Path(os.getenv("DEADLINE_PLAN_DB", "deadline-plans.sqlite3")))


PlanningTime = Annotated[datetime, Depends(planning_time)]
PlanStorage = Annotated[PlanStore, Depends(plan_store)]


def _history_entry(plan: StoredPlanVersion) -> PlanVersion:
    """Present the same immutable draft used for validation and export in intake."""
    titles = dict(plan.titles)
    return PlanVersion(
        version=plan.version_id,
        recorded=plan.request.now.isoformat(),
        sessions=[
            HistorySession.model_validate(
                {
                    "task_id": slot.task_id,
                    "title": titles[slot.task_id],
                    "start": slot.start,
                    "end": slot.end,
                }
            )
            for slot in plan.sessions
        ],
    )


def _input_revision(inputs: PlanningInputs) -> str:
    """Fingerprint the current tasks, labels, and occupied intervals."""
    tasks = sorted(
        (
            task["id"],
            task["due"],
            task["minutes"],
            task["priority"],
            task["title"],
            task["course"],
        )
        for task in inputs["tasks"]
    )
    busy = sorted({(interval["start"], interval["end"]) for interval in inputs["busy"]})
    data: tuple[object, ...] = (tasks, busy)
    if busy or inputs["calendars"]:
        data += (inputs["calendars"],)
    return sha256(json.dumps(data).encode()).hexdigest()


def _owned_version(owner: str, version_id: str, store: PlanStore) -> StoredPlanVersion:
    """Find a version belonging to the current workspace."""
    plan = store.get(owner, version_id)
    if plan is None:
        raise HTTPException(404, "The requested plan version is unavailable.")
    return plan


def _current_version(
    owner: str, version_id: str, store: PlanStore
) -> StoredPlanVersion:
    """Check that an owned version still matches the current inputs."""
    plan = _owned_version(owner, version_id, store)
    if plan.input_revision != _input_revision(planning_inputs(owner)):
        raise HTTPException(409, "Workspace inputs changed. Generate a new draft.")
    return plan


def _adapt_workspace(
    inputs: PlanningInputs, body: PreviewRequest, now: datetime
) -> IntakeScheduleRequest:
    """Apply the requested planning window to the current saved inputs."""
    covered = {
        c["source"]
        for c in inputs["calendars"]
        if c["first_day"] == body.start_date.isoformat()
        and c["timezone"] == body.timezone
    }
    sources = {c["source"] for c in inputs["calendars"]} | {
        b["source"] for b in inputs["busy"]
    }
    if sources - covered:
        raise HTTPException(
            409,
            "Reimport these calendars for the selected date and time zone: "
            + ", ".join(sorted(sources - covered)),
        )
    try:
        return request_from_intake(
            inputs, start_date=body.start_date, timezone=body.timezone, now=now
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def _draft_response(
    adapted: IntakeScheduleRequest,
    inputs: PlanningInputs,
    owner: str,
    store: PlanStore,
    result: SolveResult | ReplanResult,
) -> SchedulePreview:
    """Save a validated outcome as a new draft and prepare its response."""
    changes = None
    if isinstance(result, ReplanResult):
        changes = result.changes
        result = result.schedule
    version_id = None
    entry = None
    if (result.sessions or changes is not None) and result.status in (
        SolveStatus.FEASIBLE,
        SolveStatus.OPTIMAL,
    ):
        titles = {
            task["id"]: task["title"]
            for task in inputs["tasks"]
            if task["id"] not in adapted.excluded_task_ids
        }
        stored = store.create_draft(
            owner,
            adapted.request,
            result.sessions,
            titles=titles,
            input_revision=_input_revision(inputs),
        )
        version_id = stored.version_id
        entry = _history_entry(stored)
    return SchedulePreview(
        adapted.request.start_date,
        adapted.request.timezone,
        result,
        adapted.excluded_task_ids,
        version_id,
        changes,
        entry,
    )


@router.post("/preview")
def preview_schedule(
    body: PreviewRequest, owner: Owner, now: PlanningTime, store: PlanStorage
) -> SchedulePreview:
    """Solve confirmed work against the saved busy intervals in this workspace."""
    inputs = planning_inputs(owner)
    adapted = _adapt_workspace(inputs, body, now)
    return _draft_response(
        adapted, inputs, owner, store, solve_schedule(adapted.request)
    )


@router.post("/versions/{version_id}/replan")
def replan_version(
    version_id: str,
    body: PreviewRequest,
    owner: Owner,
    now: PlanningTime,
    store: PlanStorage,
) -> SchedulePreview:
    """Revise a prior workspace plan using current confirmed work and busy times."""
    previous = _owned_version(owner, version_id, store)
    inputs = planning_inputs(owner)
    adapted = _adapt_workspace(inputs, body, now)
    old_request = previous.request
    prerequisites = {task.id: task.prerequisite_ids for task in old_request.tasks}
    try:
        request = replace(
            adapted.request,
            tasks=tuple(
                replace(task, prerequisite_ids=prerequisites.get(task.id, ()))
                for task in adapted.request.tasks
            ),
            study_windows=old_request.study_windows,
            daily_max_minutes=old_request.daily_max_minutes,
            completed_sessions=old_request.completed_sessions,
        )
        outcome = replan_schedule(request, previous_sessions=previous.sessions)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return _draft_response(
        replace(adapted, request=request),
        inputs,
        owner,
        store,
        outcome,
    )


@router.post("/versions/{version_id}/approve")
def approve_version(
    version_id: str, owner: Owner, now: PlanningTime, store: PlanStorage
) -> ApprovalReceipt:
    """Explicitly approve the exact validated draft in this workspace."""
    plan = _current_version(owner, version_id, store)
    if plan.approved_at is None and any(
        session.start < now for session in plan.sessions
    ):
        raise HTTPException(409, "The draft has already started. Generate a new draft.")
    try:
        approved = store.approve(owner, version_id, now)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    # A successful approval returns the stored or newly recorded timestamp.
    return ApprovalReceipt(approved.version_id, cast("datetime", approved.approved_at))


@router.get("/versions/latest-approved")
def restore_approval(
    owner: Owner, store: PlanStorage, response: Response
) -> LatestApproval:
    """Restore the last approval as a workspace-scoped snapshot for review or replan."""
    response.headers["Cache-Control"] = "private, no-store"
    plan = store.latest_approved(owner)
    if plan is None:
        return LatestApproval(None)
    if validate_schedule(plan.request, plan.sessions):
        raise HTTPException(409, "The approved plan failed independent validation.")
    return LatestApproval(
        ApprovedSchedule(
            version_id=plan.version_id,
            approved_at=cast("datetime", plan.approved_at),
            start_date=plan.request.start_date,
            timezone=plan.request.timezone,
            sessions=plan.sessions,
            titles=dict(plan.titles),
            inputs_changed=plan.input_revision
            != _input_revision(planning_inputs(owner)),
        )
    )


@router.get("/versions/{version_id}/calendar.ics", response_class=Response)
def download_calendar(version_id: str, owner: Owner, store: PlanStorage) -> Response:
    """Download the latest approved version while its source inputs agree."""
    plan = _current_version(owner, version_id, store)
    if plan.approved_at is None:
        raise HTTPException(409, "Approve this plan version before downloading.")
    latest = store.latest_approved(owner)
    if latest is None or latest.version_id != plan.version_id:
        raise HTTPException(409, "Download the latest approved version.")
    try:
        calendar = export_plan_ics(latest, owner=owner, version_id=version_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return Response(
        calendar,
        media_type="text/calendar",
        headers={
            "Content-Disposition": 'attachment; filename="deadline-rescue.ics"',
            "Cache-Control": "private, no-store",
        },
    )


app = FastAPI(title="Deadline Rescue · Scheduling preview")
app.include_router(router)


@app.get("/api/intake/workspace")
def combined_workspace(owner: Owner, store: PlanStorage) -> PlanningInputs:
    """Show scheduling snapshots alongside any pre-integration intake history."""
    inputs = planning_inputs(owner)
    versions = [_history_entry(plan) for plan in store.history(owner)]
    inputs["plans"] = sorted(
        versions + inputs["plans"],
        key=lambda p: datetime.fromisoformat(p["recorded"]),
        reverse=True,
    )
    return inputs


# The intake app also serves the built UI, so mount it after the preview route.
app.mount("/", intake_app)
