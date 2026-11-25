"""Generate, approve, and export versions for the current intake workspace."""

import json
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Annotated, cast

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict

from intake.api import Owner, PlanningInputs, Short, planning_inputs
from intake.api import app as intake_app

from .export import StoredPlanVersion, export_plan_ics
from .intake_adapter import request_from_intake
from .plan_store import PlanStore
from .solver import SolveResult, SolveStatus, solve_schedule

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


@dataclass(frozen=True)
class ApprovalReceipt:
    """Server-recorded approval for one immutable version."""

    version_id: str
    approved_at: datetime


def planning_time() -> datetime:
    """Provide the server's current time as the earliest possible start."""
    return datetime.now(UTC)


def plan_store() -> PlanStore:
    """Open the scheduling sidecar selected for this app."""
    return PlanStore(Path(os.getenv("DEADLINE_PLAN_DB", "deadline-plans.sqlite3")))


PlanningTime = Annotated[datetime, Depends(planning_time)]
PlanStorage = Annotated[PlanStore, Depends(plan_store)]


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
    return sha256(json.dumps((tasks, busy)).encode()).hexdigest()


def _current_version(
    owner: str, version_id: str, store: PlanStore
) -> StoredPlanVersion:
    """Find an owned version whose source inputs still match the workspace."""
    plan = store.get(owner, version_id)
    if plan is None:
        raise HTTPException(404, "The requested plan version is unavailable.")
    if plan.input_revision != _input_revision(planning_inputs(owner)):
        raise HTTPException(409, "Workspace inputs changed. Generate a new draft.")
    return plan


@router.post("/preview")
def preview_schedule(
    body: PreviewRequest, owner: Owner, now: PlanningTime, store: PlanStorage
) -> SchedulePreview:
    """Solve confirmed work against the saved busy intervals in this workspace."""
    inputs = planning_inputs(owner)
    try:
        adapted = request_from_intake(
            inputs, start_date=body.start_date, timezone=body.timezone, now=now
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    result = solve_schedule(adapted.request)
    version_id = None
    if result.sessions and result.status in (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL):
        titles = {
            task["id"]: task["title"]
            for task in inputs["tasks"]
            if task["id"] not in adapted.excluded_task_ids
        }
        version_id = store.create_draft(
            owner,
            adapted.request,
            result.sessions,
            titles=titles,
            input_revision=_input_revision(inputs),
        ).version_id
    return SchedulePreview(
        body.start_date,
        body.timezone,
        result,
        adapted.excluded_task_ids,
        version_id,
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
# The intake app also serves the built UI, so mount it after the preview route.
app.mount("/", intake_app)
