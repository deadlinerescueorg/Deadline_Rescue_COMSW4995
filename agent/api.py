"""HTTP routes for the chat agent and the full Deadline Rescue app.

``agent.api:app`` is the complete application: the agent routes below, the
scheduling routes, and the intake routes and built UI mounted underneath.
The owner always comes from the shared ``intake.api.workspace`` dependency, so
chat, intake, approval and export all resolve the same workspace.
"""

import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Response,
    UploadFile,
)
from pydantic import BaseModel, ConfigDict

from intake.api import (
    MAX_ICS_BYTES,
    MAX_PDF_BYTES,
    Owner,
    Short,
    filename,
    upload_bytes,
)
from intake.calendars import CalendarError, zone
from scheduling.api import PlanningTime, PlanStorage, PreviewRequest, SchedulePreview
from scheduling.api import app as scheduling_app
from scheduling.plan_store import PlanStore

from .guardrails import MAX_MESSAGE_CHARS
from .llm import ChatModel, model_from_env
from .loop import TurnResult, blocker_turn, run_turn
from .memory import ActionEntry, AgentStore, ChatMessage, Proposal
from .proposals import apply_proposal
from .tools import Attachment, ToolContext, ToolError, refresh_plan

router = APIRouter(prefix="/api/agent")


def agent_store() -> AgentStore:
    """Open the agent memory database selected for this app."""
    return AgentStore(Path(os.getenv("DEADLINE_AGENT_DB", "deadline-agent.sqlite3")))


def chat_model() -> ChatModel | None:
    """Return the configured model, or None when the agent is not configured."""
    return model_from_env()


AgentMemory = Annotated[AgentStore, Depends(agent_store)]
Model = Annotated[ChatModel | None, Depends(chat_model)]


@dataclass(frozen=True)
class Services:
    """Server-trusted request context shared by the agent routes."""

    owner: str
    now: datetime
    plans: PlanStore
    memory: AgentStore


def services(
    owner: Owner, now: PlanningTime, plans: PlanStorage, memory: AgentMemory
) -> Services:
    """Bundle the workspace, clock and stores resolved for this request."""
    return Services(owner, now, plans, memory)


Workspace = Annotated[Services, Depends(services)]


def _timezone(name: str) -> str:
    """Validate an IANA zone name from the client."""
    try:
        zone(name)
    except CalendarError as error:
        raise HTTPException(422, str(error)) from error
    return name


def _attachment(file: UploadFile | None) -> Attachment | None:
    """Read an optional PDF or .ics attachment within the intake size limits."""
    if file is None or not file.filename:
        return None
    name = file.filename.lower()
    if name.endswith(".pdf"):
        data = upload_bytes(file, ".pdf", MAX_PDF_BYTES)
    elif name.endswith(".ics"):
        data = upload_bytes(file, ".ics", MAX_ICS_BYTES)
    else:
        raise HTTPException(422, "Attach a .pdf or .ics file.")
    return Attachment(filename(file), data)


def planning_window(
    start_date: Annotated[date, Form()], timezone: Annotated[Short, Form()]
) -> PreviewRequest:
    """Read the planning window the UI submitted with a chat message."""
    return PreviewRequest(start_date=start_date, timezone=_timezone(timezone))


@router.post("/chat")
def chat(
    ws: Workspace,
    model: Model,
    message: Annotated[str, Form(min_length=1, max_length=MAX_MESSAGE_CHARS)],
    window: Annotated[PreviewRequest, Depends(planning_window)],
    file: Annotated[UploadFile | None, File()] = None,
) -> TurnResult:
    """Run one chat turn in the caller's workspace."""
    ctx = ToolContext(
        owner=ws.owner,
        turn=uuid4().hex,
        now=ws.now,
        plans=ws.plans,
        memory=ws.memory,
        start_date=window.start_date,
        timezone=window.timezone,
        attachment=_attachment(file),
    )
    if model is None:
        return blocker_turn(
            ctx,
            message,
            "model:not_configured",
            "The assistant is not configured on this server, so I can't answer "
            "yet. Everything else on the page still works.",
        )
    return run_turn(model, ctx, message)


class History(BaseModel):
    """Chat transcript, action log and open proposals for a page reload."""

    messages: list[ChatMessage]
    actions: list[ActionEntry]
    proposals: list[Proposal]
    configured: bool


@router.get("/history")
def history(
    owner: Owner, memory: AgentMemory, model: Model, response: Response
) -> History:
    """Return this workspace's recent agent memory."""
    response.headers["Cache-Control"] = "private, no-store"
    return History(
        messages=memory.messages(owner),
        actions=memory.actions(owner),
        proposals=memory.proposals(owner),
        configured=model is not None,
    )


@router.delete("/history", status_code=204)
def forget(owner: Owner, memory: AgentMemory) -> Response:
    """Delete this workspace's chat, action log, decisions and proposals."""
    memory.clear(owner)
    return Response(status_code=204)


class ApplyRequest(BaseModel):
    """The planning window to replan in after applying a change."""

    model_config = ConfigDict(extra="forbid")
    start_date: date
    timezone: Short
    replan: bool = True


@dataclass(frozen=True)
class ApplyResult:
    """The settled proposal and the replanning outcome, if any."""

    proposal: Proposal
    plan: SchedulePreview | None = None
    explanation: str | None = None
    plan_error: str | None = None


def _pending(owner: str, proposal_id: str, memory: AgentStore) -> Proposal:
    """Find one of the owner's pending proposals."""
    proposal = memory.proposal(owner, proposal_id[:64])
    if proposal is None:
        raise HTTPException(404, "That proposal is unavailable.")
    if proposal.status != "pending":
        raise HTTPException(409, f"That proposal was already {proposal.status}.")
    return proposal


@router.post("/proposals/{proposal_id}/apply")
def apply(proposal_id: str, body: ApplyRequest, ws: Workspace) -> ApplyResult:
    """Apply a proposal the student selected, then replan if requested."""
    owner, now, plans, memory = ws.owner, ws.now, ws.plans, ws.memory
    proposal = _pending(owner, proposal_id, memory)
    try:
        apply_proposal(owner, proposal, plans)
    except (HTTPException, ValueError) as error:
        detail = error.detail if isinstance(error, HTTPException) else str(error)
        memory.add_action(
            owner,
            ActionEntry(
                turn=proposal.turn,
                kind="proposal",
                name=proposal.kind,
                status="error",
                summary=f"Could not apply: {detail}",
                created=now,
            ),
        )
        raise HTTPException(409, f"Could not apply this change: {detail}") from error
    memory.settle_proposal(owner, proposal.id, "applied")
    memory.add_action(
        owner,
        ActionEntry(
            turn=proposal.turn,
            kind="proposal",
            name=proposal.kind,
            status="applied",
            summary=f"Student applied: {proposal.summary}",
            created=now,
        ),
    )
    memory.add_decision(owner, proposal.turn, "applied", proposal.summary, now)
    settled = proposal.model_copy(update={"status": "applied"})
    if not body.replan:
        return ApplyResult(settled)
    ctx = ToolContext(
        owner=owner,
        turn=proposal.turn,
        now=now,
        plans=plans,
        memory=memory,
        start_date=body.start_date,
        timezone=_timezone(body.timezone),
    )
    try:
        refresh_plan(ctx)
    except ToolError as error:
        return ApplyResult(settled, plan_error=error.detail)
    return ApplyResult(settled, ctx.plan, ctx.explanation)


@router.post("/proposals/{proposal_id}/dismiss")
def dismiss(proposal_id: str, ws: Workspace) -> Proposal:
    """Dismiss a proposal without changing anything."""
    owner, now, memory = ws.owner, ws.now, ws.memory
    proposal = _pending(owner, proposal_id, memory)
    memory.settle_proposal(owner, proposal.id, "dismissed")
    memory.add_action(
        owner,
        ActionEntry(
            turn=proposal.turn,
            kind="proposal",
            name=proposal.kind,
            status="dismissed",
            summary=f"Student dismissed: {proposal.summary}",
            created=now,
        ),
    )
    return proposal.model_copy(update={"status": "dismissed"})


app = FastAPI(title="Deadline Rescue")
app.include_router(router)
# Scheduling mounts intake and the built UI at "/", so it must come last.
app.mount("/", scheduling_app)
