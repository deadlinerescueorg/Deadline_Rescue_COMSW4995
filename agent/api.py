"""HTTP routes for the chat agent and the full Deadline Rescue app.

``agent.api:app`` is the complete application: the agent routes below, the
scheduling routes, and the intake routes and built UI mounted underneath.
Every route resolves its owner through the shared ``intake.api.workspace``
dependency, which this module overrides with :func:`agent.identity.resolve_owner`
in all three apps. Chat, intake, approval and export therefore act on the same
workspace: the signed-in identity when ``DEADLINE_IDENTITY_HEADER`` is set,
otherwise the browser cookie.
"""

import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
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
    Request,
    Response,
    UploadFile,
)
from pydantic import BaseModel, ConfigDict

from intake.api import (
    MAX_ICS_BYTES,
    MAX_PDF_BYTES,
    Owner,
    Short,
    expire_workspace_cookie,
    filename,
    upload_bytes,
)
from intake.api import app as intake_app
from intake.calendars import CalendarError, zone
from scheduling.api import (
    DELETE_FAILED,
    PlanningTime,
    PlanStorage,
    PreviewRequest,
    SchedulePreview,
    delete_workspace_data,
)
from scheduling.api import app as scheduling_app
from scheduling.plan_store import PlanStore

from . import identity
from .guardrails import MAX_MESSAGE_CHARS
from .llm import ChatModel, model_from_env
from .loop import TurnResult, blocker_turn, run_turn
from .memory import ActionEntry, ActionStatus, AgentStore, ChatMessage, Proposal
from .proposals import apply_proposal
from .tools import Attachment, ToolContext, ToolError, refresh_plan

logger = logging.getLogger(__name__)

# Agent writes must come from the app's own pages. The UI sends this header on
# every agent request; a cross-site form or fetch cannot add it without a CORS
# preflight, which this app never grants.
CSRF_HEADER = "X-Requested-With"
CSRF_VALUE = "deadline-rescue"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
SAME_ORIGIN_FETCHES = frozenset({"same-origin", "none"})


def same_origin(request: Request) -> None:
    """Refuse agent writes that a browser marks as cross-site.

    * A request carrying ``X-Requested-With: deadline-rescue`` is accepted.
    * Otherwise a ``Sec-Fetch-Site`` other than ``same-origin`` or ``none``
      (a user-initiated request) is refused with 403 in every mode.
    * In identity mode, where a proxy login session would ride along on a
      forged request, a write must carry the header or
      ``Sec-Fetch-Site: same-origin``.

    Reads (GET, HEAD, OPTIONS) are not checked.
    """
    if request.method in SAFE_METHODS:
        return
    if request.headers.get(CSRF_HEADER) == CSRF_VALUE:
        return
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None and site not in SAME_ORIGIN_FETCHES:
        raise _cross_site()
    if os.getenv(identity.IDENTITY_HEADER, "").strip() and site != "same-origin":
        raise _cross_site()


def _cross_site() -> HTTPException:
    """The 403 for a write that may come from another site."""
    return HTTPException(
        403,
        "This request did not come from the Deadline Rescue page on the same site. "
        "Reload the page and try again.",
    )


router = APIRouter(prefix="/api/agent", dependencies=[Depends(same_origin)])

# Chat turns each workspace may start, per sliding window. A turn takes up to
# MAX_STEPS (8) model steps and each step up to MAX_MODEL_RETRIES (2) retries,
# so at most 24 model calls; most turns make one or two. These bound cost per
# student, but a client that drops its cookie gets a fresh allowance, so a
# deployment on a shared key should also set DEADLINE_AGENT_DAILY_TURNS.
TURNS_PER_MINUTE = 6
TURNS_PER_DAY = 100
TURN_LIMITS = (
    (timedelta(minutes=1), TURNS_PER_MINUTE),
    (timedelta(days=1), TURNS_PER_DAY),
)
TOO_MANY_REQUESTS = 429


def shared_turn_limits() -> tuple[tuple[timedelta, int], ...]:
    """Return the server-wide daily turn cap from ``DEADLINE_AGENT_DAILY_TURNS``.

    The cap counts every workspace's turns together, so it bounds the shared
    provider quota however many workspaces exist. Unset, malformed or
    non-positive values mean no server-wide cap.
    """
    raw = os.getenv("DEADLINE_AGENT_DAILY_TURNS", "").strip()
    try:
        cap = int(raw)
    except ValueError:
        return ()
    return ((timedelta(days=1), cap),) if cap > 0 else ()


def agent_store() -> AgentStore:
    """Open the agent memory database selected for this app."""
    return AgentStore(Path(os.getenv("DEADLINE_AGENT_DB", "deadline-agent.sqlite3")))


def chat_model() -> ChatModel | None:
    """Return the configured model, or None when the agent is not configured."""
    return model_from_env()


def turn_clock() -> datetime:
    """Return the wall-clock time used for rate limiting chat turns.

    It is separate from the planning clock so a frozen or shifted planning
    time cannot reset or exhaust a workspace's turn allowance.
    """
    return datetime.now(UTC)


AgentMemory = Annotated[AgentStore, Depends(agent_store)]
Model = Annotated[ChatModel | None, Depends(chat_model)]
TurnClock = Annotated[datetime, Depends(turn_clock)]


@dataclass(frozen=True)
class Services:
    """Server-trusted request context shared by the agent routes."""

    owner: str
    now: datetime
    plans: PlanStore
    memory: AgentStore
    clock: datetime


def services(
    owner: Owner,
    now: PlanningTime,
    plans: PlanStorage,
    memory: AgentMemory,
    clock: TurnClock,
) -> Services:
    """Bundle the workspace, clocks and stores resolved for this request.

    ``now`` is the planning clock; ``clock`` is wall-clock time for rate limits.
    """
    return Services(owner, now, plans, memory, clock)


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
    """Run one chat turn in the caller's workspace.

    Turns are rate limited per workspace (``TURN_LIMITS``) and optionally
    server-wide (``shared_turn_limits``); a refused turn is a 429 with
    ``Retry-After`` and changes nothing.
    """
    if not message.strip():
        raise HTTPException(422, "Write a message for the assistant.")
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
    refused = ws.memory.admit_turn(
        ws.owner, ws.clock, TURN_LIMITS, global_limits=shared_turn_limits()
    )
    if refused is not None:
        reason = (
            "The assistant is busy and has reached its daily message limit."
            if refused.shared
            else "You are sending messages faster than the assistant allows."
        )
        raise HTTPException(
            TOO_MANY_REQUESTS,
            f"{reason} Please wait {refused.wait} seconds and try again.",
            headers={"Retry-After": str(refused.wait)},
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
    owner: Owner,
    memory: AgentMemory,
    model: Model,
    clock: TurnClock,
    response: Response,
) -> History:
    """Return this workspace's recent agent memory.

    Proposals left ``applying`` by an apply that never finished (for example a
    crash) for longer than ``STALE_CLAIM`` are returned to pending first.
    """
    response.headers["Cache-Control"] = "private, no-store"
    memory.recover_stale_claims(owner, clock)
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


def _owned(owner: str, proposal_id: str, memory: AgentStore) -> Proposal:
    """Find one of the owner's proposals."""
    proposal = memory.proposal(owner, proposal_id[:64])
    if proposal is None:
        raise HTTPException(404, "That proposal is unavailable.")
    return proposal


def _log_proposal(
    ws: Services, proposal: Proposal, status: ActionStatus, summary: str
) -> None:
    """Record what happened to a proposal in the action log."""
    ws.memory.add_action(
        ws.owner,
        ActionEntry(
            turn=proposal.turn,
            kind="proposal",
            name=proposal.kind,
            status=status,
            summary=summary,
            created=ws.now,
        ),
    )


@router.post("/proposals/{proposal_id}/apply")
def apply(proposal_id: str, body: ApplyRequest, ws: Workspace) -> ApplyResult:
    """Apply a proposal the student selected, then replan if requested.

    The proposal is claimed before its change runs, so a double-click or a
    racing dismiss cannot make it take effect twice. A failed change returns
    the proposal to pending so the student can dismiss it.
    """
    owner, memory = ws.owner, ws.memory
    proposal = _owned(owner, proposal_id, memory)
    window = PreviewRequest(
        start_date=body.start_date, timezone=_timezone(body.timezone)
    )
    if not memory.claim_proposal(owner, proposal.id, now=ws.clock):
        current = _owned(owner, proposal_id, memory)
        raise HTTPException(409, f"That proposal is already {current.status}.")
    try:
        apply_proposal(owner, proposal, ws.plans)
    except (HTTPException, ValueError) as error:
        memory.release_proposal(owner, proposal.id)
        detail = error.detail if isinstance(error, HTTPException) else str(error)
        _log_proposal(ws, proposal, "error", f"Could not apply: {detail}")
        raise HTTPException(409, f"Could not apply this change: {detail}") from error
    except Exception:
        memory.release_proposal(owner, proposal.id)
        raise
    memory.finish_proposal(owner, proposal.id)
    _log_proposal(ws, proposal, "applied", f"Student applied: {proposal.summary}")
    memory.add_decision(owner, proposal.turn, "applied", proposal.summary, ws.now)
    settled = proposal.model_copy(update={"status": "applied"})
    if not body.replan:
        return ApplyResult(settled)
    ctx = ToolContext(
        owner=owner,
        turn=proposal.turn,
        now=ws.now,
        plans=ws.plans,
        memory=memory,
        start_date=window.start_date,
        timezone=window.timezone,
    )
    try:
        refresh_plan(ctx)
    except ToolError as error:
        return ApplyResult(settled, plan_error=error.detail)
    except Exception:
        # The change is committed; report the replanning failure instead of a 500.
        logger.exception("Replanning after an applied proposal failed")
        return ApplyResult(
            settled, plan_error="Replanning failed unexpectedly. Try Replan schedule."
        )
    return ApplyResult(settled, ctx.plan, ctx.explanation)


@router.post("/proposals/{proposal_id}/dismiss")
def dismiss(proposal_id: str, ws: Workspace) -> Proposal:
    """Dismiss a pending proposal without changing anything."""
    proposal = _owned(ws.owner, proposal_id, ws.memory)
    if not ws.memory.dismiss_proposal(ws.owner, proposal.id):
        current = _owned(ws.owner, proposal_id, ws.memory)
        raise HTTPException(409, f"That proposal is already {current.status}.")
    _log_proposal(ws, proposal, "dismissed", f"Student dismissed: {proposal.summary}")
    ws.memory.add_decision(
        ws.owner, proposal.turn, "dismissed", proposal.summary, ws.now
    )
    return proposal.model_copy(update={"status": "dismissed"})


app = FastAPI(title="Deadline Rescue")
app.include_router(router)


@app.delete(
    "/api/intake/workspace",
    status_code=204,
    dependencies=[Depends(same_origin)],
)
def delete_workspace(
    owner: Owner, memory: AgentMemory, plans: PlanStorage, response: Response
) -> None:
    """Delete everything this workspace stored, in every store, then expire it.

    Agent memory (chat, action log, decisions, proposals) goes first, then
    scheduling (plans, approvals, limits), then intake (assignments, work,
    calendars). Chat-turn rate-limit rows (timestamps only) are kept on
    purpose: in sign-in mode the owner is stable, so deleting must not reset
    the user's turn allowance. A cookie workspace gets a new owner anyway.

    Raises:
        HTTPException: 503 if a store fails. Each step is idempotent and the
            cookie is only expired after the last one, so a retry finishes.
    """
    try:
        memory.clear(owner)
        delete_workspace_data(owner, plans)
    except sqlite3.Error as error:
        raise HTTPException(503, DELETE_FAILED) from error
    expire_workspace_cookie(response)


# Resolve every route's owner from a trusted identity header when configured.
identity.install(app, scheduling_app, intake_app)
# Scheduling mounts intake and the built UI at "/", so it must come last.
app.mount("/", scheduling_app)
