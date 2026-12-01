"""One agent turn: retrieve memory, route through tools, and end in a known state.

Decision flow (proposal section 2):

1. Retrieve the workspace snapshot, decisions related to the message, and a
   short window of recent chat, and put them in front of the model so it does
   not rely on chat history alone.
2. Let the model call tools. Each call is schema-validated and runs against
   the server-trusted workspace. A tool that keeps failing gets at most two
   retries in a turn; a third failure ends the turn with a stated blocker.
3. Model failures (timeouts, rate limits, malformed responses) are retried at
   most twice. If they persist, the turn ends with a blocker and nothing in
   the workspace changes, so the last valid plan is preserved.
4. Every turn ends as exactly one of: ``plan`` (a validated draft or a
   certified infeasible result), ``clarification`` (a question for the
   student), ``blocker`` (what is blocked and why, including a turn whose only
   planning result was ``unresolved``), or ``answer``.
"""

import json
import logging
import time
from collections import Counter
from collections.abc import Callable
from time import monotonic
from typing import Any, Literal

from pydantic import BaseModel

from intake.documents import Candidate
from scheduling.api import SchedulePreview
from scheduling.solver import SolveStatus

from .guardrails import MAX_MESSAGE_CHARS, SYSTEM_PROMPT, fence
from .llm import ChatModel, Message, ModelError, ModelErrorKind, ModelReply
from .memory import ActionEntry, ActionKind, ActionStatus, Proposal
from .tools import (
    NoArgs,
    ToolContext,
    attachment_note,
    clock_line,
    get_workspace,
    run_tool,
    tool_schemas,
)

MAX_STEPS = 8
MAX_TOOL_RETRIES = 2
MAX_MODEL_RETRIES = 2
HISTORY_MESSAGES = 10
BACKOFF_SECONDS = (1.0, 2.0)
# Wall-clock budget for one turn, checked before each model call.
MAX_TURN_SECONDS = 90.0

logger = logging.getLogger(__name__)

Outcome = Literal["plan", "clarification", "blocker", "answer"]


class TurnResult(BaseModel):
    """Everything the UI needs to render one agent turn."""

    turn: str
    outcome: Outcome
    reply: str
    blocked_step: str | None = None
    plan: SchedulePreview | None = None
    explanation: str | None = None
    proposals: list[Proposal] = []
    candidates: list[Candidate] = []
    download_url: str | None = None
    actions: list[ActionEntry] = []
    last_approved_version_id: str | None = None
    model_calls: int = 0
    tool_calls: int = 0


class _Turn:
    """Mutable bookkeeping for one turn."""

    def __init__(self, ctx: ToolContext, sleep: Callable[[float], None]) -> None:
        self.ctx = ctx
        self.sleep = sleep
        self.started = monotonic()
        self.actions: list[ActionEntry] = []
        self.model_calls = 0
        self.tool_calls = 0

    def log(
        self, kind: ActionKind, name: str, status: ActionStatus, summary: str
    ) -> None:
        """Persist and remember one action-log entry."""
        entry = ActionEntry(
            turn=self.ctx.turn,
            kind=kind,
            name=name,
            status=status,
            summary=summary[:500],
            created=self.ctx.now,
        )
        self.actions.append(self.ctx.memory.add_action(self.ctx.owner, entry))

    def call_model(
        self, model: ChatModel, messages: list[Message], tools: list[dict[str, Any]]
    ) -> ModelReply:
        """Call the model, retrying retryable failures at most twice."""
        attempt = 0
        while True:
            if attempt and monotonic() - self.started > MAX_TURN_SECONDS:
                raise ModelError(
                    ModelErrorKind.TIMEOUT, "This turn ran out of time before a retry."
                )
            self.model_calls += 1
            try:
                reply = model.complete(messages, tools)
            except ModelError as error:
                failure = error
            else:
                if reply.content.strip() or reply.tool_calls:
                    return reply
                failure = ModelError(
                    ModelErrorKind.MALFORMED, "The model returned an empty reply."
                )
            self.log("model", model.name, "error", failure.detail)
            if not failure.retryable or attempt >= MAX_MODEL_RETRIES:
                raise failure
            if failure.kind is ModelErrorKind.RATE_LIMITED:
                self.sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
            attempt += 1


def _context_messages(ctx: ToolContext, message: str) -> list[Message]:
    """Build the system prompt, retrieved memory, recent chat, and the message."""
    decisions = {
        (d.created, d.text): d
        for d in [
            *ctx.memory.search_decisions(ctx.owner, message),
            *ctx.memory.recent_decisions(ctx.owner, 3),
        ]
    }
    memory = (
        clock_line(ctx)
        + "\n"
        + attachment_note(ctx)
        + "Workspace memory retrieved for this turn.\n"
        + get_workspace(ctx, NoArgs())
        + "\nRelated earlier decisions:\n"
        + fence(
            [
                {"kind": d.kind, "text": d.text, "when": d.created.isoformat()}
                for d in decisions.values()
            ],
            source="decision log",
        )
    )
    history: list[Message] = [
        {"role": m.role, "content": m.content}
        for m in ctx.memory.messages(ctx.owner, HISTORY_MESSAGES)
    ]
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": memory},
        *history,
        {"role": "user", "content": message},
    ]


def _assistant_message(reply: ModelReply) -> Message:
    """Echo the model's tool-calling message back in wire format."""
    return {
        "role": "assistant",
        "content": reply.content or None,
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in reply.tool_calls
        ],
    }


def _finish(
    turn: _Turn,
    outcome: Outcome,
    reply: str,
    blocked_step: str | None = None,
) -> TurnResult:
    """Record the reply and decision, and package the result."""
    ctx = turn.ctx
    text = reply.strip()
    ctx.memory.add_message(ctx.owner, ctx.turn, "assistant", text, ctx.now)
    if outcome in ("clarification", "blocker"):
        ctx.memory.add_decision(ctx.owner, ctx.turn, outcome, text, ctx.now)
    approved = ctx.plans.latest_approved(ctx.owner)
    return TurnResult(
        turn=ctx.turn,
        outcome=outcome,
        reply=text,
        blocked_step=blocked_step,
        plan=ctx.plan,
        explanation=ctx.explanation,
        proposals=ctx.proposals,
        candidates=ctx.candidates,
        download_url=ctx.download_url,
        actions=turn.actions,
        last_approved_version_id=None if approved is None else approved.version_id,
        model_calls=turn.model_calls,
        tool_calls=turn.tool_calls,
    )


def _changes_so_far(turn: _Turn) -> str:
    """Say what this turn already did, so a blocker never overstates safety."""
    ctx = turn.ctx
    done: list[str] = []
    if ctx.drafted:
        versions = ", ".join(version[:8] for version in ctx.drafted)
        done.append(f"drafted version {versions} (not approved)")
    if ctx.proposals:
        count = len(ctx.proposals)
        done.append(f"{count} proposal{'s' if count > 1 else ''} waiting for you")
    if any(
        a.name == "import_calendar_attachment" and a.status == "ok"
        for a in turn.actions
    ):
        done.append("imported the attached calendar")
    if not done:
        return "Your plan and records were not changed."
    return "Already done this turn: " + "; ".join(done) + ". Nothing else changed."


def blocker_turn(ctx: ToolContext, message: str, step: str, reason: str) -> TurnResult:
    """End a turn before calling any model, for example when none is configured."""
    turn = _Turn(ctx, time.sleep)
    ctx.memory.add_message(ctx.owner, ctx.turn, "user", message, ctx.now)
    turn.log("model", step, "error", reason)
    return _finish(turn, "blocker", reason, step)


def run_turn(
    model: ChatModel,
    ctx: ToolContext,
    message: str,
    *,
    sleep: Callable[[float], None] | None = None,
) -> TurnResult:
    """Run one student message through the model and tools to a final state.

    ``sleep`` waits between rate-limited retries; it defaults to
    :func:`time.sleep`, looked up at call time.
    """
    message = message.strip()[:MAX_MESSAGE_CHARS]
    turn = _Turn(ctx, sleep or time.sleep)
    try:
        messages = _context_messages(ctx, message)
    except Exception:
        logger.exception("Could not retrieve agent memory")
        ctx.memory.add_message(ctx.owner, ctx.turn, "user", message, ctx.now)
        turn.log("tool", "memory", "error", "Could not read the workspace memory.")
        return _finish(
            turn,
            "blocker",
            "I could not read your saved workspace just now. "
            "Your plan and records were not changed.",
            "memory",
        )
    ctx.memory.add_message(ctx.owner, ctx.turn, "user", message, ctx.now)
    return _route(model, turn, messages)


def _final(turn: _Turn, text: str, outstanding: dict[str, str]) -> TurnResult:
    """Finish a turn whose model reply called no tools.

    A tool whose latest call failed means the model gave up on that step, so
    the turn is a blocker that names it rather than a plain answer. A turn
    whose every planning result was ``unresolved`` produced no usable plan, so
    it is a ``solver:unresolved`` blocker; the preview is still returned so the
    student sees that the search timed out rather than proved infeasibility.
    """
    ctx = turn.ctx
    if outstanding:
        return _finish(turn, "blocker", text, f"tool:{next(reversed(outstanding))}")
    if ctx.planned and all(s is SolveStatus.UNRESOLVED for s in ctx.planned):
        return _finish(turn, "blocker", text, "solver:unresolved")
    return _finish(turn, "plan" if ctx.plan is not None else "answer", text)


def _route(model: ChatModel, turn: _Turn, messages: list[Message]) -> TurnResult:
    """Alternate model calls and tool calls until the turn reaches an outcome."""
    ctx = turn.ctx
    tools = tool_schemas(ctx)
    failures: Counter[str] = Counter()
    # Tools whose latest call failed; a later success of the same tool clears it.
    outstanding: dict[str, str] = {}
    reported_flags = 0
    for _ in range(MAX_STEPS):
        if monotonic() - turn.started > MAX_TURN_SECONDS:
            return _finish(
                turn,
                "blocker",
                "This turn ran out of time. " + _changes_so_far(turn),
                "turn_timeout",
            )
        try:
            reply = turn.call_model(model, messages, tools)
        except ModelError as error:
            return _finish(
                turn,
                "blocker",
                f"{error.detail} {_changes_so_far(turn)} Please try again in a moment.",
                f"model:{error.kind.value}",
            )
        if not reply.tool_calls:
            return _final(turn, reply.content, outstanding)
        messages.append(_assistant_message(reply))
        for call in reply.tool_calls:
            turn.tool_calls += 1
            name = call.name[:60]
            result = run_tool(ctx, call.name, call.arguments)
            turn.log("tool", name, "ok" if result.ok else "error", result.summary)
            # A refusal the model explains is a normal answer, not a blocked step.
            outstanding.pop(name, None)
            if not result.ok and not result.refusal:
                outstanding[name] = result.summary
            for flag in ctx.flags[reported_flags:]:
                turn.log("guardrail", "untrusted_data", "flagged", flag)
            reported_flags = len(ctx.flags)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": result.content
                    if result.ok
                    else json.dumps({"error": result.content}),
                }
            )
            if not result.ok:
                failures[call.name] += 1
                if failures[call.name] > MAX_TOOL_RETRIES:
                    return _finish(
                        turn,
                        "blocker",
                        f"I could not complete {name} after "
                        f"{MAX_TOOL_RETRIES + 1} attempts: {result.summary} "
                        + _changes_so_far(turn),
                        f"tool:{name}",
                    )
            if ctx.clarification is not None:
                return _finish(turn, "clarification", ctx.clarification)
    return _finish(
        turn,
        "blocker",
        "This request needed more steps than one turn allows. "
        + _changes_so_far(turn)
        + " Try asking for one thing at a time.",
        "step_limit",
    )
