"""Generate a read-only scheduling draft for the current intake workspace."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict

from intake.api import Owner, Short, planning_inputs
from intake.api import app as intake_app

from .intake_adapter import request_from_intake
from .solver import SolveResult, solve_schedule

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


def planning_time() -> datetime:
    """Provide the server's current time as the earliest possible start."""
    return datetime.now(UTC)


@router.post("/preview")
def preview_schedule(
    body: PreviewRequest, owner: Owner, now: Annotated[datetime, Depends(planning_time)]
) -> SchedulePreview:
    """Solve confirmed work against the saved busy intervals in this workspace."""
    inputs = planning_inputs(owner)
    try:
        adapted = request_from_intake(
            inputs, start_date=body.start_date, timezone=body.timezone, now=now
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return SchedulePreview(
        body.start_date,
        body.timezone,
        solve_schedule(adapted.request),
        adapted.excluded_task_ids,
    )


app = FastAPI(title="Deadline Rescue · Scheduling preview")
app.include_router(router)
# The intake app also serves the built UI, so mount it after the preview route.
app.mount("/", intake_app)
