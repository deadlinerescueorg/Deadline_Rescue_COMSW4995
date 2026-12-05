"""Generate, revise, approve, and export workspace schedule versions."""

import json
import logging
import os
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Annotated, cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.responses import PlainTextResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from intake.api import (
    BodyLimitRoute,
    Confirmation,
    Confirmed,
    Finished,
    FinishRequest,
    Owner,
    PlanningInputs,
    PlanVersion,
    Short,
    check_recorded,
    expire_workspace_cookie,
    finish_task,
    log_work_capped,
    planning_inputs,
)
from intake.api import Session as HistorySession
from intake.api import app as intake_app
from intake.api import confirm as intake_confirm
from intake.api import database as intake_database
from intake.api import delete_owner_data as delete_intake_data

from .checkins import (
    CheckIn,
    Outcome,
    session_blocks,
    session_id_for,
    split_by_local_day,
)
from .constraints import RestSettings, StudentConstraints, apply_constraints
from .explain import (
    STATUS_TEXT,
    explain_changes,
    explain_head_starts,
    explain_infeasible,
    explain_order,
    explain_rest,
    explain_spacing,
    explain_triage,
    explain_waiting,
    rest_conflict,
)
from .export import StoredPlanVersion, export_feed_ics, export_plan_ics
from .feed import (
    FEED_PATH,
    FeedRateLimiter,
    hash_token,
    install_log_redaction,
    is_well_formed,
    new_token,
)
from .intake_adapter import IntakeScheduleRequest, request_from_intake
from .models import BLOCK_MINUTES, ScheduleRequest, Session, as_utc
from .pace_report import (
    PaceReport,
    apply_suggestions,
    build_report,
)
from .pace_report import (
    pace_tasks as _pace_tasks,
)
from .plan_store import (
    MAX_UNAPPROVED_DRAFTS,
    PlanStore,
    StaleConstraintsError,
    StaleReminderError,
    UnreadableVersionError,
)
from .recap import Recap, build_recap
from .reminders import REMINDER_CHOICES
from .replan import PlanDiff, ReplanResult, replan_schedule
from .solver import SolveResult, SolveStatus, solve_schedule
from .validation import TaskShortfall, task_shortfalls, validate_schedule

router = APIRouter(prefix="/api/scheduling")
logger = logging.getLogger(__name__)

# The feed URL is a credential, and web servers log request paths: strip the
# token from their access logs as soon as this module is loaded.
install_log_redaction()


class PreviewRequest(BaseModel):
    """Calendar anchor and time zone selected for the draft.

    ``triage`` asks for the best plan anyway when the work cannot all fit:
    the result is then ``triage`` with per-task shortfalls instead of
    ``infeasible`` (see ``solver.solve_schedule``). Work that fits still gets
    an ordinary complete plan.

    ``allow_rest_once`` is the student's "allow this once": this one draft
    may use rest time (days off, meal times, before or after study times),
    but only where nothing else is left. The saved rest rules are unchanged
    and apply again to the next plan.
    """

    model_config = ConfigDict(extra="forbid")
    start_date: date
    timezone: Short
    triage: bool = False
    allow_rest_once: bool = False


@dataclass(frozen=True)
class SchedulePreview:
    """A solver outcome with the calendar fields needed to display the draft.

    ``explanation`` is plain text derived deterministically from the solved
    request, or None when there is nothing to explain:

    * ``infeasible``: the first deadline whose work exceeds the free study
      time before it (minutes needed versus available), or a note that only
      the combination of ordering, limits and busy time fails.
    * ``feasible``/``optimal`` replans with changes: one line per moved,
      added or removed future block, joined with newlines. None when the
      replan changed nothing and for first drafts without head starts.
    * ``triage``: a calm summary of what fits, each task cut short or
      skipped (``result.shortfalls``) and why, followed by any change lines.
    * Planned outcomes (``feasible``, ``optimal``, ``triage``) also say, for
      each assignment due after the window, how much of its fair share is
      planned now as a head start, ahead of any change lines.
    * ``unresolved``, ``solver_error``, ``invalid_plan``: the status text,
      which says the search is not proof that the work cannot fit and that
      nothing was changed.

    ``at_risk`` is empty unless the status is ``infeasible``. Then it lists
    the task ids the best triage plan would cut short (the same shortfalls
    a triage draft reports), largest missing time first, then earliest
    deadline, so the UI can start the extension email on the worst one.

    ``rest_conflict`` is true when the work does not all fit (``infeasible``
    or ``triage``) and allowing rest time once would help, by the capacity
    count (see ``explain.rest_conflict``), so the UI can offer "allow this
    once" and a way to the Rest settings. Plans with rest rules also say
    what rest they kept, or what rest time an allowed-once plan used.
    """

    start_date: date
    timezone: str
    result: SolveResult
    excluded_task_ids: tuple[str, ...]
    version_id: str | None
    changes: PlanDiff | None = None
    history_entry: PlanVersion | None = None
    explanation: str | None = None
    at_risk: tuple[str, ...] = ()
    rest_conflict: bool = False


@dataclass(frozen=True)
class ApprovalReceipt:
    """Server-recorded approval for one immutable version."""

    version_id: str
    approved_at: datetime


@dataclass(frozen=True)
class ApprovedSchedule:
    """An approved snapshot and its freshness against the current workspace.

    A triage snapshot also carries its shortfalls and their explanation, so
    a restored plan is never shown as covering everything.
    """

    version_id: str
    approved_at: datetime
    start_date: date
    timezone: str
    sessions: tuple[Session, ...]
    titles: dict[str, str]
    inputs_changed: bool
    shortfalls: tuple[TaskShortfall, ...] = ()
    explanation: str | None = None
    checkins: tuple[CheckIn, ...] = ()
    valid: bool = True
    invalid_reason: str | None = None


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
    entry = PlanVersion(
        start_date=plan.request.start_date.isoformat(),
        timezone=plan.request.timezone,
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
    if plan.triage:
        gaps = task_shortfalls(plan.request, plan.sessions)
        entry["shortfalls"] = [asdict(gap) for gap in gaps]
        entry["explanation"] = explain_triage(plan.request, gaps, titles)
    return entry


def _input_revision(
    inputs: PlanningInputs, constraints: StudentConstraints | None = None
) -> str:
    """Fingerprint the current tasks, labels, links, occupied intervals and limits.

    Empty or absent student constraints and links leave the fingerprint
    unchanged, so versions saved before either existed stay current.
    """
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
    # Links (stage order) only join the fingerprint when there are some, so
    # versions saved before they existed stay current.
    links = sorted(
        (task["id"], prerequisite)
        for task in inputs["tasks"]
        for prerequisite in task.get("prerequisites", [])
    )
    if links:
        data += (("links", links),)
    # Likewise exams: marking or unmarking one changes the plan.
    exams = sorted(task["id"] for task in inputs["tasks"] if task.get("kind") == "exam")
    if exams:
        data += (("exams", exams),)
    if constraints is not None and not constraints.is_empty:
        data += (("constraints", constraints.fingerprint()),)
    return sha256(json.dumps(data).encode()).hexdigest()


def _owned_version(owner: str, version_id: str, store: PlanStore) -> StoredPlanVersion:
    """Find a version belonging to the current workspace.

    Unknown versions answer 404, which also covers unapproved drafts pruned
    beyond the newest ``MAX_UNAPPROVED_DRAFTS``. A stored version that no
    longer decodes answers 410 rather than a server error.
    """
    try:
        plan = store.get(owner, version_id)
    except UnreadableVersionError as error:
        raise HTTPException(
            410,
            "This plan version can no longer be read, for example because its "
            "time zone is no longer supported. Generate a new draft.",
        ) from error
    if plan is None:
        raise HTTPException(
            404,
            "The requested plan version is unavailable. Only the newest "
            f"{MAX_UNAPPROVED_DRAFTS} unapproved drafts are kept; generate a new "
            "draft.",
        )
    return plan


def current_version(owner: str, version_id: str, store: PlanStore) -> StoredPlanVersion:
    """Check that an owned version still matches the current inputs."""
    plan = _owned_version(owner, version_id, store)
    if plan.input_revision != _plan_revision(owner, plan, store):
        raise HTTPException(409, "Workspace inputs changed. Generate a new draft.")
    return plan


def workspace_revision(owner: str, store: PlanStore) -> str:
    """Fingerprint the owner's current intake inputs and declared constraints."""
    return _input_revision(planning_inputs(owner), store.constraints(owner))


def _plan_revision(owner: str, plan: StoredPlanVersion, store: PlanStore) -> str:
    """Fingerprint the inputs as ``plan`` sees them.

    Work the student checked in as ``done`` is exactly what the plan asked for,
    so it is added back to the remaining minutes: doing the plan does not make
    the plan look out of date. Partly work changes the remaining minutes, and a
    missed session changes the fingerprint directly because it logs nothing,
    so both leave the approval needing a refresh.
    """
    done: dict[str, int] = {}
    missed: list[str] = []
    for checkin in store.checkins(owner, plan.version_id):
        if checkin.outcome == "done":
            done[checkin.task_id] = (
                done.get(checkin.task_id, 0) + checkin.logged_minutes
            )
        elif checkin.outcome == "missed":
            missed.append(checkin.session_id)
    inputs = planning_inputs(owner)
    if done:
        inputs["tasks"] = [
            {**task, "minutes": task["minutes"] + done.get(task["id"], 0)}
            for task in inputs["tasks"]
        ]
    revision = _input_revision(inputs, store.constraints(owner))
    if not missed:
        return revision
    return sha256(json.dumps([revision, sorted(missed)]).encode()).hexdigest()


def logged_work(owner: str) -> list[tuple[datetime, int]]:
    """Read the owner's intake work entries as (recorded instant, minutes).

    Entries whose timestamp cannot be read as a timezone-aware instant are
    skipped rather than failing the plan.
    """
    with intake_database() as db:
        rows = db.execute(
            "SELECT recorded, minutes FROM intake_work WHERE owner=?", (owner,)
        ).fetchall()
    entries: list[tuple[datetime, int]] = []
    for recorded, minutes in rows:
        try:
            stamp = datetime.fromisoformat(recorded)
        except (TypeError, ValueError):
            continue
        if stamp.tzinfo is not None and isinstance(minutes, int):
            entries.append((stamp, minutes))
    return entries


def workspace_request(
    owner: str, body: PreviewRequest, now: datetime, store: PlanStore
) -> IntakeScheduleRequest:
    """Build the request a new draft would use from the owner's current inputs."""
    return _adapt_workspace(
        planning_inputs(owner), body, now, store.constraints(owner), logged_work(owner)
    )


def _adapt_workspace(
    inputs: PlanningInputs,
    body: PreviewRequest,
    now: datetime,
    constraints: StudentConstraints | None = None,
    logged: list[tuple[datetime, int]] | None = None,
) -> IntakeScheduleRequest:
    """Apply the requested planning window and student limits to saved inputs.

    Work logged today (in the request's time zone) uses up today's daily limit.
    ``allow_rest_once`` opens the saved rest rules for this request only.
    """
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
        adapted = request_from_intake(
            inputs,
            start_date=body.start_date,
            timezone=body.timezone,
            now=now,
            logged=logged or (),
        )
        request = adapted.request
        if constraints is not None:
            request = apply_constraints(request, constraints)
        if body.allow_rest_once:
            request = replace(request, rest_allowed_once=True)
        return replace(adapted, request=request)
    except (OverflowError, ValueError) as error:
        raise HTTPException(422, str(error)) from error


@dataclass(frozen=True)
class SolvedInputs:
    """The exact inputs and limits a request was built from."""

    inputs: PlanningInputs
    constraints: StudentConstraints | None

    @property
    def revision(self) -> str:
        """Fingerprint of what was solved, not of what is stored now."""
        return _input_revision(self.inputs, self.constraints)


# Triage answers by request. Equally weighted tasks can compete for one short
# stretch, and the solver runs in parallel, so two solves of the same request
# may leave different tasks short. The preview's at-risk ranking and the
# extension-email endpoint both ask "which tasks does triage leave short?"; they
# must get one answer, so it is solved once and shared. Free study blocks
# depend on ``now`` only through the half-hour grid, so ``now`` is floored to
# it in the key; entries age out as the clock moves on.
_TRIAGE_CACHE: OrderedDict[ScheduleRequest, SolveResult] = OrderedDict()
_TRIAGE_CACHE_SIZE = 16
_TRIAGE_LOCK = threading.Lock()


def _grid_now(request: ScheduleRequest) -> ScheduleRequest:
    """Return ``request`` with ``now`` floored to the 30-minute block grid."""
    moment = as_utc(request.now)
    floored = moment.replace(
        minute=moment.minute - moment.minute % BLOCK_MINUTES,
        second=0,
        microsecond=0,
    )
    return replace(request, now=floored)


def triage_cache_clear() -> None:
    """Forget every shared triage answer (used by tests)."""
    with _TRIAGE_LOCK:
        _TRIAGE_CACHE.clear()


def triage_result(request: ScheduleRequest) -> SolveResult:
    """Return the best-plan-anyway outcome of ``request``, solved once.

    The preview's ``at_risk`` list and the extension-email endpoint both read
    their shortfalls from here, so the assignment the picker starts on is
    always one the endpoint agrees is short.

    Raises:
        Exception: Whatever the solver raises; failures are not cached.
    """
    key = _grid_now(request)
    with _TRIAGE_LOCK:
        if key in _TRIAGE_CACHE:
            _TRIAGE_CACHE.move_to_end(key)
            return _TRIAGE_CACHE[key]
    result = solve_schedule(request, triage=True)
    if result.status not in (
        SolveStatus.FEASIBLE,
        SolveStatus.OPTIMAL,
        SolveStatus.TRIAGE,
    ):
        # A timeout or solver error is not an answer worth sharing; the next
        # reader should try again.
        return result
    with _TRIAGE_LOCK:
        # A concurrent solve of the same request may have finished first;
        # keep its answer so every reader sees one.
        result = _TRIAGE_CACHE.setdefault(key, result)
        while len(_TRIAGE_CACHE) > _TRIAGE_CACHE_SIZE:
            _TRIAGE_CACHE.popitem(last=False)
    return result


def _at_risk(request: ScheduleRequest, result: SolveResult) -> tuple[str, ...]:
    """Name the tasks an infeasible request would leave short, worst first.

    Uses the triage plan's shortfalls, so the answer matches what "Make the
    best plan anyway" would report. Empty when the request is not infeasible
    or triage cannot give an answer.
    """
    if result.status != SolveStatus.INFEASIBLE:
        return ()
    try:
        triage = triage_result(request)
    except Exception:
        # Advisory only: never lose the infeasible answer the student asked for.
        logger.exception("Could not rank the at-risk assignments")
        return ()
    due = {task.id: task.due for task in request.tasks}
    ranked = sorted(
        (item for item in triage.shortfalls if item.missing_minutes > 0),
        key=lambda item: (-item.missing_minutes, due[item.task_id], item.task_id),
    )
    return tuple(item.task_id for item in ranked)


def _explanation(
    request: ScheduleRequest,
    result: SolveResult,
    changes: PlanDiff | None,
    titles: dict[str, str],
    waiting: Sequence[str] = (),
) -> str | None:
    """Explain an outcome from the solved request (see ``SchedulePreview``)."""
    status = result.status
    if status == SolveStatus.INFEASIBLE:
        return explain_infeasible(request, titles)
    if status in (SolveStatus.FEASIBLE, SolveStatus.OPTIMAL, SolveStatus.TRIAGE):
        lines = explain_rest(request, result.sessions)
        lines.extend(explain_head_starts(request, result.sessions, titles))
        lines.extend(explain_spacing(request, result.sessions, titles))
        lines.extend(explain_order(request, result.sessions, titles))
        lines.extend(explain_waiting(waiting, titles))
        if changes:
            lines.extend(explain_changes(changes, request, titles))
        if status == SolveStatus.TRIAGE:
            lines.insert(0, explain_triage(request, result.shortfalls, titles))
        return "\n".join(lines) or None
    return STATUS_TEXT[status]


def _draft_response(
    adapted: IntakeScheduleRequest,
    solved: SolvedInputs,
    owner: str,
    store: PlanStore,
    result: SolveResult | ReplanResult,
) -> SchedulePreview:
    """Save a validated outcome as a new draft and prepare its response.

    ``solved`` holds the values the request was built from, so the stored
    fingerprint describes exactly what was solved even if the student edits
    tasks or limits while the solver runs.
    """
    inputs = solved.inputs
    changes = None
    if isinstance(result, ReplanResult):
        changes = result.changes
        result = result.schedule
    version_id = None
    entry = None
    names = {task["id"]: task["title"] for task in inputs["tasks"]}
    waiting = [task_id for task_id, _ in adapted.waiting]
    # Stored with the version: only tasks the request planned.
    titles = {
        task_id: title
        for task_id, title in names.items()
        if task_id not in adapted.excluded_task_ids and task_id not in waiting
    }
    if (result.sessions or changes is not None) and result.status in (
        SolveStatus.FEASIBLE,
        SolveStatus.OPTIMAL,
        SolveStatus.TRIAGE,
    ):
        stored = store.save_draft(
            StoredPlanVersion(
                owner,
                uuid4().hex,
                adapted.request,
                result.sessions,
                tuple(sorted(titles.items())),
                input_revision=solved.revision,
                triage=result.status == SolveStatus.TRIAGE,
            )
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
        _explanation(adapted.request, result, changes, names, waiting),
        _at_risk(adapted.request, result),
        rest_conflict(adapted.request, result),
    )


@router.post("/preview")
def preview_schedule(
    body: PreviewRequest, owner: Owner, now: PlanningTime, store: PlanStorage
) -> SchedulePreview:
    """Solve confirmed work against the saved busy intervals in this workspace."""
    inputs = planning_inputs(owner)
    constraints = store.constraints(owner)
    adapted = _adapt_workspace(inputs, body, now, constraints, logged_work(owner))
    result = (
        solve_schedule(adapted.request, triage=True)
        if body.triage
        else solve_schedule(adapted.request)
    )
    return _draft_response(
        adapted, SolvedInputs(inputs, constraints), owner, store, result
    )


@dataclass(frozen=True)
class ReplanInputs:
    """A replan's baseline, the exact request to solve and what it came from."""

    previous: StoredPlanVersion
    adapted: IntakeScheduleRequest
    solved: SolvedInputs


def replan_request(
    owner: str, version_id: str, body: PreviewRequest, now: datetime, store: PlanStore
) -> ReplanInputs:
    """Build the request a replan of ``version_id`` solves, for any caller.

    The request uses current confirmed work, busy times, logged work and
    prerequisite links (stage order), and keeps the baseline's completed
    sessions. Declared constraints replace the baseline's daily limit and
    study windows once a workspace has saved them; otherwise the baseline's
    apply. Rest rules only ever come from saved constraints, so they are
    always the current ones, and a baseline that was allowed rest time once
    does not pass that on: only this request's ``allow_rest_once`` does. Raises
    HTTPException 404 for an unknown version, 409 for calendars that need a
    reimport or a baseline that no longer fits the request, and 422 for bad
    input.
    """
    previous = _owned_version(owner, version_id, store)
    inputs = planning_inputs(owner)
    constraints = store.constraints(owner)
    adapted = _adapt_workspace(inputs, body, now, constraints, logged_work(owner))
    old_request = previous.request
    request = adapted.request
    try:
        request = replace(
            request,
            study_windows=(
                old_request.study_windows
                if constraints is None
                else request.study_windows
            ),
            daily_max_minutes=(
                old_request.daily_max_minutes
                if constraints is None
                else constraints.daily_max_minutes
            ),
            completed_sessions=old_request.completed_sessions,
        )
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return ReplanInputs(
        previous,
        replace(adapted, request=request),
        SolvedInputs(inputs, constraints),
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
    plan = replan_request(owner, version_id, body, now, store)
    try:
        outcome = replan_schedule(
            plan.adapted.request,
            previous_sessions=plan.previous.sessions,
            triage=body.triage,
        )
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return _draft_response(plan.adapted, plan.solved, owner, store, outcome)


@router.post("/versions/{version_id}/approve")
def approve_version(
    version_id: str, owner: Owner, now: PlanningTime, store: PlanStorage
) -> ApprovalReceipt:
    """Explicitly approve the exact validated draft in this workspace."""
    plan = current_version(owner, version_id, store)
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


# A focus session may begin a little before its planned start (the UI offers
# "Start session" this early), so a check-in is accepted from then on.
EARLY_CHECK_IN = timedelta(minutes=15)


class CheckInRequest(BaseModel):
    """How one planned session went; ``minutes`` only for ``partly``.

    ``actual_minutes`` comes from the focus timer: the minutes it measured
    (pauses excluded). It is optional, only for ``done`` and ``partly``, and
    is stored for pace learning without changing the work logged.
    """

    model_config = ConfigDict(extra="forbid")
    task_id: Short
    start: AwareDatetime
    outcome: Outcome
    minutes: int | None = Field(default=None, gt=0, le=24 * 60)
    actual_minutes: int | None = Field(default=None, gt=0, le=24 * 60)


@dataclass(frozen=True)
class CheckInReceipt:
    """The stored check-in plus what the tap changed.

    ``already_recorded`` marks a repeat tap or retry: nothing new was logged and
    the original answer is returned. ``superseded`` marks a check-in on a
    version that is no longer the latest approval; the work was still logged
    but the client should not offer a replan from it. ``actual_minutes`` is
    the focus timer's real minutes stored with the first answer, or ``None``.
    """

    session_id: str
    task_id: str
    start: datetime
    end: datetime
    outcome: Outcome
    logged_minutes: int
    actual_minutes: int | None
    already_recorded: bool
    superseded: bool


@router.post("/versions/{version_id}/checkins")
def check_in_session(
    version_id: str,
    body: CheckInRequest,
    owner: Owner,
    now: PlanningTime,
    store: PlanStorage,
) -> CheckInReceipt:
    """Record how a finished session went, logging completed work once.

    Check-ins are idempotent per session and approved version: the first one
    wins. They are accepted on any approved version, not only the latest,
    because the student really did the work (or not) under that plan: work is
    logged, and the receipt says ``superseded`` so no replan is offered from a
    stale plan. A draft that was never approved is refused (409), as is a
    session more than ``EARLY_CHECK_IN`` from its start (409); after that it
    is accepted before its planned end, which is how the focus timer's "I'm
    done" checks in. Raises
    422 when the session is not in the plan, ``minutes`` does not fit the
    outcome and session length, or ``actual_minutes`` comes with ``missed``.
    The timer's ``actual_minutes`` is stored with the check-in (first answer
    wins) and never logged as work, so progress stays capped at the estimate.
    """
    plan = _owned_version(owner, version_id, store)
    if plan.approved_at is None:
        raise HTTPException(409, "Approve this plan before checking in on it.")
    try:
        start = as_utc(body.start)
    except (ValueError, OverflowError) as error:
        raise HTTPException(422, "That session start is not a valid time.") from error
    block = next(
        (
            b
            for b in session_blocks(plan.sessions)
            if b.task_id == body.task_id and b.start == start
        ),
        None,
    )
    if block is None:
        raise HTTPException(422, "That session is not part of this plan.")
    if block.start - EARLY_CHECK_IN > now:
        raise HTTPException(409, "That session has not started yet.")
    length = int((block.end - block.start).total_seconds() // 60)
    planned = {"done": length, "partly": body.minutes, "missed": 0}[body.outcome]
    if body.outcome == "partly" and (body.minutes is None or body.minutes > length):
        raise HTTPException(422, f"Choose 1 to {length} minutes for a partial session.")
    if body.outcome != "partly" and body.minutes is not None:
        raise HTTPException(422, "Minutes only apply to a partly done session.")
    if body.outcome == "missed" and body.actual_minutes is not None:
        raise HTTPException(422, "Timed minutes only apply to work you did.")
    # Work belongs to the local day(s) it was planned on, in the plan's zone.
    # A session over local midnight is split so each day's study limit is
    # charged for its own share. The block comes from the stored plan, never
    # the client.
    pieces = split_by_local_day(block.start, planned or 0, plan.request.timezone)
    for at, _ in pieces:
        check_recorded(at, (block.start, block.end))
    session_id = session_id_for(block.task_id, block.start)
    entry_id = str(uuid5(NAMESPACE_URL, f"checkin:{owner}:{version_id}:{session_id}"))
    checkin = CheckIn(
        session_id,
        block.task_id,
        block.start,
        block.end,
        body.outcome,
        0,
        body.actual_minutes,
    )

    # Every local day the session touches, whatever this answer's minutes.
    days = split_by_local_day(block.start, length, plan.request.timezone)

    def log_pieces() -> int:
        """Log each local day's share once and return the minutes logged in all.

        A session within one day logs under the session's own entry id. A
        session over midnight logs each day's share under an id derived from
        that id and the day's place in the session, chosen by the session and
        never by this answer's minutes, so a retry after a stop (even with
        other "partly" minutes) finds every day it already logged and keeps
        that first share; only days not yet logged take this answer's share.
        An entry under the session's own id there was left by a release that
        stamped the whole session on its start day (or logged a share that
        fell on that day alone): that total is kept, with nothing added.
        """
        if len(days) == 1:
            return log_work_capped(
                owner, block.task_id, entry_id, planned or 0, recorded=days[0][0]
            )
        earlier = log_work_capped(owner, block.task_id, entry_id, 0)
        if earlier:
            return earlier
        shares = dict(enumerate(minutes for _, minutes in pieces))
        return sum(
            log_work_capped(
                owner,
                block.task_id,
                str(uuid5(NAMESPACE_URL, f"{entry_id}:{index}")),
                shares.get(index, 0),
                recorded=at,
            )
            for index, (at, _) in enumerate(days)
        )

    try:
        stored, existed = store.record_checkin(
            owner, version_id, checkin, log_work=log_pieces, recorded_at=now
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    latest = store.latest_approved(owner)
    return CheckInReceipt(
        stored.session_id,
        stored.task_id,
        stored.start,
        stored.end,
        stored.outcome,
        stored.logged_minutes,
        stored.actual_minutes,
        already_recorded=existed,
        superseded=latest is None or latest.version_id != version_id,
    )


INVALID_APPROVAL_REASON = (
    "This approved plan no longer fits. Replan to fit your details."
)


@router.get("/versions/latest-approved")
def restore_approval(
    owner: Owner, store: PlanStorage, response: Response
) -> LatestApproval:
    """Restore the last approval as a workspace-scoped snapshot for review or replan."""
    response.headers["Cache-Control"] = "private, no-store"
    plan = store.latest_approved(owner)
    if plan is None:
        return LatestApproval(None)
    titles = dict(plan.titles)
    if validate_schedule(plan.request, plan.sessions, partial=plan.triage):
        # Answering 409 would block restoring the approval on every page load,
        # so the plan is returned flagged and the UI asks the student to replan.
        return LatestApproval(
            ApprovedSchedule(
                version_id=plan.version_id,
                approved_at=cast("datetime", plan.approved_at),
                start_date=plan.request.start_date,
                timezone=plan.request.timezone,
                sessions=plan.sessions,
                titles=titles,
                inputs_changed=True,
                checkins=tuple(store.checkins(owner, plan.version_id)),
                valid=False,
                invalid_reason=INVALID_APPROVAL_REASON,
            )
        )
    shortfalls = task_shortfalls(plan.request, plan.sessions) if plan.triage else ()
    return LatestApproval(
        ApprovedSchedule(
            version_id=plan.version_id,
            approved_at=cast("datetime", plan.approved_at),
            start_date=plan.request.start_date,
            timezone=plan.request.timezone,
            sessions=plan.sessions,
            titles=titles,
            inputs_changed=plan.input_revision != _plan_revision(owner, plan, store),
            checkins=tuple(store.checkins(owner, plan.version_id)),
            shortfalls=shortfalls,
            explanation=(
                explain_triage(plan.request, shortfalls, titles) if shortfalls else None
            ),
        )
    )


@router.get("/versions/{version_id}/calendar.ics", response_class=Response)
def download_calendar(version_id: str, owner: Owner, store: PlanStorage) -> Response:
    """Download the latest approved version while its source inputs agree."""
    plan = current_version(owner, version_id, store)
    if plan.approved_at is None:
        raise HTTPException(409, "Approve this plan version before downloading.")
    latest = store.latest_approved(owner)
    if latest is None or latest.version_id != plan.version_id:
        raise HTTPException(409, "Download the latest approved version.")
    try:
        calendar = export_plan_ics(
            latest,
            owner=owner,
            version_id=version_id,
            reminder_minutes=store.reminder_minutes(owner),
        )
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


# --- Calendar subscription feed ------------------------------------------------
# A student subscribes once in Google, Apple or Outlook Calendar. The URL holds
# an unguessable token, so the read route needs no cookie (calendar apps cannot
# send one). Creating and revoking the link are ordinary owner-scoped writes.

CSRF_HEADER = "X-Requested-With"
CSRF_VALUE = "deadline-rescue"
# Calendar apps are asked to poll hourly; shared caches must never keep a copy,
# and clients revalidate with the ETag so revocation takes effect at once.
FEED_CACHE_CONTROL = "private, no-cache"
# Sent on every answer from the public route, including errors.
FEED_HEADERS = {
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "X-Content-Type-Options": "nosniff",
}
_FEED_LIMITER = FeedRateLimiter()


def feed_limiter() -> FeedRateLimiter:
    """Provide the process-wide limiter for the public feed route."""
    return _FEED_LIMITER


FeedLimits = Annotated[FeedRateLimiter, Depends(feed_limiter)]


def require_csrf_header(request: Request) -> None:
    """Refuse a feed write that lacks the app's own ``X-Requested-With`` header.

    A cross-site form or fetch cannot add the header without a CORS preflight,
    which this app never grants. It is required outright (not only when the
    browser marks the request cross-site) because these writes create or
    destroy a credential.
    """
    if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise HTTPException(
            403,
            "This request did not come from the Deadline Rescue page. "
            "Reload the page and try again.",
        )


@router.get("/feed")
def feed_status(
    owner: Owner, store: PlanStorage, response: Response
) -> dict[str, bool | str]:
    """Say whether a feed link exists. The token is never returned again."""
    response.headers["Cache-Control"] = "private, no-store"
    created = store.feed_created(owner)
    if created is None:
        return {"active": False}
    return {"active": True, "created_at": created.isoformat()}


@router.post("/feed", status_code=201, dependencies=[Depends(require_csrf_header)])
def create_feed(
    owner: Owner,
    store: PlanStorage,
    now: PlanningTime,
    response: Response,
    limits: FeedLimits,
) -> dict[str, str]:
    """Create the feed link, or replace it (which revokes the old one).

    The response is the only time the token is shown; the server keeps its
    SHA-256 digest. The URL is relative: the page adds its own origin.
    """
    response.headers["Cache-Control"] = "private, no-store"
    wait = limits.creations.hit(hash_token(owner))
    if wait is not None:
        raise HTTPException(
            429,
            "You have made several calendar links in a row. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    token = new_token()
    store.set_feed(owner, hash_token(token), now)
    return {"url": f"{FEED_PATH}/{token}.ics", "created_at": now.isoformat()}


@router.delete("/feed", status_code=204, dependencies=[Depends(require_csrf_header)])
def revoke_feed(owner: Owner, store: PlanStorage) -> None:
    """Turn the feed off. Repeating it is harmless."""
    store.clear_feed(owner)


def _feed_error(status: int, headers: dict[str, str] | None = None) -> Response:
    """A plain-text answer that says nothing about why, with the feed headers."""
    text = {404: "Not Found", 429: "Too Many Requests", 503: "Unavailable"}[status]
    return PlainTextResponse(
        text + "\n",
        status,
        headers={**FEED_HEADERS, "Cache-Control": "no-store", **(headers or {})},
    )


def _feed_access(
    limits: FeedRateLimiter, digest: str, owner: str | None
) -> str | Response:
    """The owner to serve, or the 404 or 429 that refuses the request.

    Guessers share one budget that real subscribers never draw on. A real
    token is charged to its own window only once it matched a feed, so junk
    tokens cannot evict that window from the bounded table and reset it.
    """
    if owner is None:
        wait = limits.unknown.hit()
        return _feed_error(404) if wait is None else _rate_limited(wait)
    wait = limits.check(digest) or limits.overall.hit()
    return owner if wait is None else _rate_limited(wait)


def _rate_limited(wait: int) -> Response:
    """A 429 telling the client how many seconds to wait."""
    return _feed_error(429, {"Retry-After": str(wait)})


def _etag_matches(header: str | None, etag: str) -> bool:
    """Whether an ``If-None-Match`` header lists ``etag`` (weak match, or ``*``)."""
    if header is None:
        return False
    candidates = {part.strip().removeprefix("W/") for part in header.split(",")}
    return "*" in candidates or etag in candidates


@router.api_route("/feed/{token}.ics", methods=["GET", "HEAD"], response_class=Response)
def read_feed(
    token: str, request: Request, store: PlanStorage, limits: FeedLimits
) -> Response:
    """Serve an owner's latest approved plan to a calendar app, without sign-in.

    Only the token in the URL authorizes it. Unknown, malformed and revoked
    tokens all answer the same plain 404. The body is the latest approved
    plan's events and nothing else, and it keeps being served after the
    student's inputs change (the plan stays approved until they approve a new
    one). With no approval yet it is a valid empty calendar.
    """
    digest = hash_token(token)
    try:
        owner = store.feed_owner(digest) if is_well_formed(token) else None
        granted = _feed_access(limits, digest, owner)
        if isinstance(granted, Response):
            return granted
        # The setting is read per request, so a change reaches the calendar app
        # on its next refresh.
        body = export_feed_ics(
            store.latest_approved_strict(granted),
            owner=granted,
            reminder_minutes=store.reminder_minutes(granted),
        )
    except sqlite3.Error:
        logger.exception("The feed store could not be read.")
        return _feed_error(503, {"Retry-After": "60"})
    except ValueError:
        # Covers a plan that fails validation and one that no longer decodes.
        # Never log the owner or token. Answering with an error keeps what the
        # subscriber's app already has, instead of emptying their calendar or
        # serving an older approval.
        logger.warning("A subscribed plan could not be served.")
        return _feed_error(503, {"Retry-After": "300"})
    etag = f'"{sha256(body).hexdigest()[:32]}"'
    headers = {**FEED_HEADERS, "Cache-Control": FEED_CACHE_CONTROL, "ETag": etag}
    if _etag_matches(request.headers.get("If-None-Match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="text/calendar", headers=headers)


class ConstraintsRecord(StudentConstraints):
    """Limits plus the revision they were saved at (``/constraints``).

    ``revision`` is 0 until the first save. A PUT that carries it is refused
    with 409 when another tab saved since; omitting it replaces the limits
    unconditionally.
    """

    revision: int | None = Field(default=None, ge=0)


STALE_LIMITS = "Your limits changed in another tab. Here are the latest."


@router.get("/constraints")
def read_constraints(owner: Owner, store: PlanStorage) -> ConstraintsRecord:
    """Return the limits this workspace declared, or none, with their revision."""
    current, revision = store.constraints_state(owner)
    return ConstraintsRecord(**current.model_dump(), revision=revision)


@router.put("/constraints")
def save_constraints(
    body: ConstraintsRecord, owner: Owner, store: PlanStorage
) -> ConstraintsRecord:
    """Replace this workspace's declared limits for future drafts and replans.

    Changing them alters the input fingerprint, so earlier drafts can no longer
    be approved or downloaded until the student replans. A body without
    ``rest`` keeps the saved rest rules, so an editor (or an older client)
    that only knows the limits never wipes them; ``/constraints/rest``
    changes them on their own.

    Raises:
        HTTPException: 409 when ``revision`` is given and the limits changed
            since, so a stale tab cannot silently drop the newer change.
    """
    limits = StudentConstraints.model_validate(body.model_dump(exclude={"revision"}))
    keep_rest = "rest" not in body.model_fields_set

    def change(current: StudentConstraints) -> StudentConstraints:
        """Replace the limits, keeping the saved rest rules unless given."""
        return limits.model_copy(update={"rest": current.rest}) if keep_rest else limits

    try:
        saved, revision = store.update_constraints(
            owner, change, expected_revision=body.revision
        )
    except StaleConstraintsError:
        raise HTTPException(409, STALE_LIMITS) from None
    return ConstraintsRecord(**saved.model_dump(), revision=revision)


class RestRecord(RestSettings):
    """New rest rules and the limits revision they were edited from.

    ``revision`` works as for ``ConstraintsRecord``: given and stale, the
    save is refused with 409; omitted, the rules are replaced regardless.
    """

    revision: int | None = Field(default=None, ge=0)


STALE_REST = "Your rest settings changed in another tab. Here are the latest."


@router.put("/constraints/rest")
def save_rest(body: RestRecord, owner: Owner, store: PlanStorage) -> ConstraintsRecord:
    """Replace only the rest rules (days off, meals, study times).

    The daily limit, blocked time and study hours stay as saved, read and
    written in one transaction. Returns every limit with the new revision.
    Like any limit change, this makes earlier drafts stale.

    Raises:
        HTTPException: 409 when ``revision`` is given and the limits changed
            since.
    """
    rest = RestSettings.model_validate(body.model_dump(exclude={"revision"}))
    try:
        saved, revision = store.update_constraints(
            owner,
            lambda current: current.model_copy(update={"rest": rest}),
            expected_revision=body.revision,
        )
    except StaleConstraintsError:
        raise HTTPException(409, STALE_REST) from None
    return ConstraintsRecord(**saved.model_dump(), revision=revision)


class ReminderRecord(BaseModel):
    """The calendar reminder lead time (``/reminders``).

    ``minutes`` is 0 (Off), 5, 10, 15 or 30. ``revision`` is 0 until the first
    save; a PUT that carries it is refused with 409 when another tab saved
    since, and omitting it saves unconditionally.
    """

    model_config = ConfigDict(extra="forbid")
    minutes: int
    revision: int | None = Field(default=None, ge=0)


STALE_REMINDER = "Your reminder changed in another tab. Here is the latest."


@router.get("/reminders")
def read_reminders(owner: Owner, store: PlanStorage) -> ReminderRecord:
    """Return how long before a session the calendar reminds the student."""
    minutes, revision = store.reminder_state(owner)
    return ReminderRecord(minutes=minutes, revision=revision)


@router.put("/reminders")
def save_reminders(
    body: ReminderRecord, owner: Owner, store: PlanStorage
) -> ReminderRecord:
    """Save the reminder lead time. It never makes an approved plan stale.

    Raises:
        HTTPException: 422 for a lead time that is not offered; 409 when
            ``revision`` is given and the setting changed since.
    """
    if body.minutes not in REMINDER_CHOICES:
        raise HTTPException(
            422, f"Choose Off or one of {list(REMINDER_CHOICES[1:])} minutes."
        )
    try:
        minutes, revision = store.save_reminder(
            owner, body.minutes, expected_revision=body.revision
        )
    except StaleReminderError:
        raise HTTPException(409, STALE_REMINDER) from None
    return ReminderRecord(minutes=minutes, revision=revision)


app = FastAPI(title="Deadline Rescue · Scheduling preview")


class PaceApplyItem(BaseModel):
    """One suggestion the student accepted, as they saw it."""

    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(max_length=64)
    from_minutes: int = Field(gt=0, le=20_160)
    to_minutes: int = Field(gt=0, le=20_160)
    # The task revision the student saw; see ``intake.api.StaleTask``.
    revision: int = Field(ge=1)


class PaceApply(BaseModel):
    """The suggestions to accept (``POST /pace/apply``)."""

    model_config = ConfigDict(extra="forbid")
    tasks: list[PaceApplyItem] = Field(min_length=1, max_length=200)


@router.get("/pace")
def read_pace(owner: Owner, store: PlanStorage) -> PaceReport:
    """Show the learned pace and optional per-task estimate suggestions."""
    return build_report(owner, store)


@router.post("/pace/apply", dependencies=[Depends(require_csrf_header)])
def apply_pace(
    body: PaceApply, owner: Owner, store: PlanStorage
) -> dict[str, list[str]]:
    """Accept suggestions: change those estimates, which invalidates old drafts.

    A suggestion is applied only when the task still has the ``revision`` the
    student saw and the pace still suggests the ``from_minutes`` to
    ``to_minutes`` change they saw. Otherwise nothing is written and the answer
    is 409, so the page refreshes and re-offers. The student then replans
    through the normal path, so the independent validator checks the new plan.
    """
    wanted = {
        item.task_id: (item.from_minutes, item.to_minutes, item.revision)
        for item in body.tasks
    }
    return {"applied": apply_suggestions(owner, store, wanted)}


@router.get("/recap")
def read_recap(
    owner: Owner,
    store: PlanStorage,
    now: PlanningTime,
    week: date | None = None,
    tz: Annotated[str | None, Query(max_length=100)] = None,
) -> Recap:
    """Show the gentle recap of one local week (default: the current one).

    ``week`` is any date in the wanted Monday-to-Sunday week; ``tz`` is the
    student's IANA zone (default: the approved plan's). Read-only.
    """
    try:
        return build_recap(owner, store, now=now, week=week, timezone=tz)
    except (KeyError, ValueError, OSError) as error:
        raise HTTPException(422, "That time zone is not recognised.") from error


app.include_router(router)

# Intake writes that pace learning must see as they happen. They are served
# under /api/intake ahead of the mounted intake app, through intake's own
# body-limited route class, and call the same intake functions.
intake_hooks = APIRouter(prefix="/api/intake", route_class=BodyLimitRoute)


def _remember_pace(owner: str, store: PlanStore) -> None:
    """Record what intake holds now: new tasks' first estimates, others' totals.

    Best effort: pace learning is optional, so a plan-store failure is logged
    and never fails or blocks the intake write around it; the next read of
    the workspace or pace records the tasks instead.
    """
    try:
        store.sync_pace(owner, _pace_tasks(planning_inputs(owner)))
    except sqlite3.Error:
        logger.warning("Could not record estimates for pace learning.", exc_info=True)


@intake_hooks.post("/confirm")
def confirm_remembering_estimates(
    body: Confirmation, owner: Owner, store: PlanStorage
) -> Confirmed:
    """Save reviewed tasks through intake, remembering their first estimates.

    Pace learning compares each task's first estimate with the time it took.
    Saved tasks are recorded before the write (so an edit cannot become a
    task's first estimate) and new ones right after it, instead of waiting
    for the next read of the workspace or pace. If the process stops between
    the write and the record, the next read records them as before.
    """
    _remember_pace(owner, store)
    confirmed = intake_confirm(body, owner)
    _remember_pace(owner, store)
    return confirmed


@intake_hooks.post("/tasks/{task_id}/finish")
def finish_early(
    task_id: UUID, body: FinishRequest, owner: Owner, store: PlanStorage
) -> Finished:
    """Mark a task done early and record it for pace learning at once.

    The estimate drops to the minutes logged (see ``intake.api.finish_task``),
    so the task is a finished sample that took less than its first estimate,
    and it stays one if the student clears it before the next read.
    """
    _remember_pace(owner, store)
    finished = finish_task(owner, str(task_id), body.revision)
    _remember_pace(owner, store)
    return finished


app.include_router(intake_hooks)


@app.get("/api/intake/workspace")
def combined_workspace(owner: Owner, store: PlanStorage) -> PlanningInputs:
    """Show scheduling snapshots alongside any pre-integration intake history."""
    inputs = planning_inputs(owner)
    # Remember first estimates before the student can edit them.
    store.sync_pace(owner, _pace_tasks(inputs))
    versions = [_history_entry(plan) for plan in store.history(owner)]
    inputs["plans"] = sorted(
        versions + inputs["plans"],
        key=lambda p: datetime.fromisoformat(p["recorded"]),
        reverse=True,
    )
    return inputs


DELETE_FAILED = "Some of your data could not be deleted. Retry to finish deleting it."


def delete_workspace_data(owner: str, store: PlanStore) -> None:
    """Delete ``owner``'s scheduling data, then its intake data.

    The stores are separate SQLite files, so this is not one transaction. Each
    step is idempotent and intake goes last: if a step fails, the assignments
    are still visible and the cookie still names this workspace, so the
    student can retry and the delete picks up where it stopped.
    """
    store.delete_owner(owner)
    delete_intake_data(owner)


@app.delete("/api/intake/workspace", status_code=204)
def delete_workspace(owner: Owner, store: PlanStorage, response: Response) -> None:
    """Delete plans, approvals, limits and intake records, then expire the cookie.

    Raises:
        HTTPException: 503 if a store fails; nothing is half-hidden and a retry
            finishes the delete.
    """
    try:
        delete_workspace_data(owner, store)
    except sqlite3.Error as error:
        raise HTTPException(503, DELETE_FAILED) from error
    expire_workspace_cookie(response)


# The intake app also serves the built UI, so mount it after the preview route.
app.mount("/", intake_app)
