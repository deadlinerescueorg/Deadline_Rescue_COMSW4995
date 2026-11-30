"""Mount router in the team FastAPI app. The standalone app also serves the built UI.

Endpoints live under ``/api/intake`` (see ``intake/README.md`` for the table).
Confirmed tasks and busy intervals are stored per *workspace* in SQLite:

* ``intake_tasks`` - one row per (owner, candidate UUID); ``due`` is UTC ISO
  8601 and ``timezone`` records the zone the student confirmed it in.
* ``intake_busy`` - half-open UTC intervals keyed by (owner, source file).

``owner`` comes from the :func:`workspace` dependency, which the team app is
expected to override with its authenticated user identifier.
"""

import json
import os
import re
import secrets
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Response,
    UploadFile,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

# Pydantic needs typing_extensions.TypedDict on Python < 3.12 to build
# response schemas from TypedDict return annotations.
from typing_extensions import TypedDict

from .calendars import BusyInterval, CalendarError, busy_intervals, zone
from .documents import Candidate, DocumentError, extract, pdf_pages

MAX_TASKS = 30
MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_ICS_BYTES = 1024 * 1024
COOKIE_NAME = "dr_workspace"
COOKIE_MAX_AGE = 30 * 24 * 60 * 60
# secrets.token_urlsafe(32) always yields 43 URL-safe base64 characters.
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS intake_tasks (
    owner TEXT, id TEXT, title TEXT, course TEXT, due TEXT, timezone TEXT,
    minutes INTEGER, priority TEXT, source TEXT, page INTEGER, excerpt TEXT,
    PRIMARY KEY(owner,id));
CREATE TABLE IF NOT EXISTS intake_busy (
    owner TEXT, source TEXT, start TEXT, end TEXT,
    PRIMARY KEY(owner,source,start,end));
CREATE TABLE IF NOT EXISTS intake_calendars (
    owner TEXT, source TEXT, first_day TEXT, timezone TEXT, PRIMARY KEY(owner,source));
CREATE TABLE IF NOT EXISTS intake_work (
    owner TEXT, entry TEXT, task TEXT, minutes INTEGER, recorded TEXT,
    PRIMARY KEY(owner,entry));
CREATE INDEX IF NOT EXISTS work_by_task ON intake_work(owner,task);
CREATE TABLE IF NOT EXISTS intake_plans (
    version INTEGER PRIMARY KEY, owner TEXT, request TEXT, recorded TEXT,
    sessions TEXT, UNIQUE(owner,request));
"""

router = APIRouter(prefix="/api/intake")
Short = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


@contextmanager
def database() -> Generator[sqlite3.Connection, None, None]:
    """Open the SQLite store (``$DEADLINE_DB``) inside a single transaction.

    The transaction commits when the block exits normally and rolls back if it
    raises, so each request's writes are atomic.
    """
    conn = sqlite3.connect(os.getenv("DEADLINE_DB", "deadline.sqlite3"), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.executescript(SCHEMA)
            yield conn
    finally:
        conn.close()


def workspace(
    response: Response, dr_workspace: Annotated[str | None, Cookie()] = None
) -> str:
    """Return the browser workspace id, issuing a new cookie when absent or invalid.

    The team app should override this dependency with its authenticated user id.
    ``agent.api:app`` does so when ``DEADLINE_IDENTITY_HEADER`` is set; this
    cookie fallback then refuses to run, so a standalone intake or scheduling
    server cannot silently ignore the sign-in requirement.
    """
    if os.getenv("DEADLINE_IDENTITY_HEADER", "").strip():
        raise HTTPException(
            503, "Sign-in is enabled; serve the app with agent.api:app."
        )
    if dr_workspace and TOKEN.fullmatch(dr_workspace):
        return dr_workspace
    token = secrets.token_urlsafe(32)
    response.set_cookie(
        COOKIE_NAME,
        token,
        httponly=True,
        samesite="strict",
        secure=os.getenv("COOKIE_SECURE") == "1",
        max_age=COOKIE_MAX_AGE,
    )
    return token


Owner = Annotated[str, Depends(workspace)]


class Instructions(BaseModel):
    """Pasted assignment text."""

    text: str = Field(min_length=1, max_length=80_000)


class Task(BaseModel):
    """A reviewed assignment. ``due`` is a naive local time in the batch zone."""

    id: UUID
    title: Short
    course: Short
    due: datetime
    minutes: int = Field(gt=0, le=20160)
    priority: Literal["low", "normal", "high"]
    source: Short
    page: int = Field(ge=1, le=50)
    excerpt: str = Field(max_length=80_000)


class Confirmation(BaseModel):
    """A batch of reviewed tasks confirmed in one time zone."""

    tasks: list[Task] = Field(min_length=1, max_length=MAX_TASKS)
    timezone: Short


class SavedTask(TypedDict):
    """A confirmed task as stored, with ``due`` in UTC ISO 8601."""

    id: str
    title: str
    course: str
    due: str
    timezone: str
    minutes: int
    priority: str
    source: str
    page: int
    excerpt: str

    completed_minutes: int
    estimated_minutes: int


class SavedBusy(BusyInterval):
    """A stored busy interval and the calendar file it came from."""

    source: str


class Session(BaseModel):
    """One session from the solver's independently validated output."""

    task_id: UUID
    title: Short
    start: datetime
    end: datetime


class PlanVersion(TypedDict):
    """Immutable schedule snapshot with its creation time."""

    version: int | str
    recorded: str
    sessions: list[Session]


class WorkEntry(BaseModel):
    """One completed work increment. Reuse entry_id when retrying."""

    entry_id: UUID
    minutes: int = Field(gt=0, le=20160)


class CalendarWindow(TypedDict):
    """The local date and zone used when expanding an imported calendar."""

    source: str
    first_day: str
    timezone: str


class PlanningInputs(TypedDict):
    """Everything the scheduler needs for one workspace."""

    tasks: list[SavedTask]
    busy: list[SavedBusy]
    calendars: list[CalendarWindow]
    plans: list[PlanVersion]


class Confirmed(TypedDict):
    """Result of ``POST /confirm``."""

    confirmed: int


class Imported(TypedDict):
    """Result of ``POST /calendar``."""

    count: int
    source: str


@router.post("/parse/text")
def parse_text(body: Instructions) -> list[Candidate]:
    """Extract editable candidates from pasted instructions."""
    try:
        return extract([body.text], "Pasted instructions")
    except DocumentError as exc:
        raise HTTPException(422, str(exc)) from exc


def upload_bytes(file: UploadFile, suffix: str, limit: int) -> bytes:
    """Read an upload, enforcing its extension and a byte ``limit``.

    Raises:
        HTTPException: 422 for the wrong extension, 413 when over ``limit``.
    """
    if not (file.filename or "").lower().endswith(suffix):
        raise HTTPException(422, f"Choose a {suffix} file.")
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"File exceeds {limit // 1024} KiB.")
    return data


def filename(file: UploadFile) -> str:
    """Return the upload's base name, stripped of any client-side directories."""
    return (file.filename or "Upload").replace("\\", "/").split("/")[-1][:200]


@router.post("/parse/pdf")
def parse_pdf(file: Annotated[UploadFile, File()]) -> list[Candidate]:
    """Extract candidates, with page numbers, from a selectable-text PDF."""
    data = upload_bytes(file, ".pdf", MAX_PDF_BYTES)
    try:
        return extract(pdf_pages(data), filename(file))
    except DocumentError as exc:
        raise HTTPException(422, str(exc)) from exc


def planning_inputs(owner: str) -> PlanningInputs:
    """Return confirmed tasks and busy intervals for a trusted ``owner`` id."""
    with database() as db:
        db.execute("BEGIN")
        tasks = db.execute(
            "SELECT id,title,course,due,timezone,t.minutes AS estimated_minutes,"
            " COALESCE(w.done,0) AS completed_minutes,"
            " MAX(0,t.minutes-COALESCE(w.done,0)) AS minutes,priority,source,"
            " page,excerpt FROM intake_tasks t LEFT JOIN"
            " (SELECT task,SUM(minutes) AS done FROM intake_work WHERE owner=?"
            " GROUP BY task) w ON t.id=w.task WHERE t.owner=? ORDER BY due,title",
            (owner, owner),
        )
        # Rows mirror the SELECT column lists and the column types in SCHEMA.
        saved = cast("list[SavedTask]", [dict(row) for row in tasks])
        spans = db.execute(
            "SELECT source, start, end FROM intake_busy WHERE owner=?"
            " ORDER BY start, end",
            (owner,),
        )
        busy = cast("list[SavedBusy]", [dict(row) for row in spans])
        plans = db.execute(
            "SELECT version, recorded, sessions FROM intake_plans "
            "WHERE owner=? ORDER BY version DESC",
            (owner,),
        )
        calendars = db.execute(
            "SELECT source,first_day,timezone FROM intake_calendars WHERE owner=?"
            " ORDER BY source",
            (owner,),
        )
        return {
            "calendars": cast("list[CalendarWindow]", [dict(row) for row in calendars]),
            "tasks": saved,
            "busy": busy,
            "plans": [
                PlanVersion(
                    version=r["version"],
                    recorded=r["recorded"],
                    sessions=[
                        Session.model_validate(v) for v in json.loads(r["sessions"])
                    ],
                )
                for r in plans
            ],
        }


def search_tasks(owner: str, query: str, course: str = "") -> list[str]:
    """Retrieve task IDs by literal words across titles and supporting passages.

    Build a workspace-local full-text index for this small academic workload.
    Quoting tokens keeps student input out of the FTS query language.
    """
    words = re.findall(r"\w+", query[:200])
    if not words:
        return []
    with database() as db:
        db.execute(
            "CREATE VIRTUAL TABLE temp.lookup USING fts5(id UNINDEXED,title,excerpt)"
        )
        db.execute(
            "INSERT INTO lookup SELECT id,title,excerpt FROM intake_tasks"
            " WHERE owner=? AND (?='' OR course=?)",
            (owner, course, course),
        )
        rows = db.execute(
            "SELECT id FROM lookup WHERE lookup MATCH ? ORDER BY rank,id",
            (" AND ".join(f'"{word}"' for word in words),),
        )
        return [row[0] for row in rows]


@router.get("/search")
def search_workspace(owner: Owner, q: Short, course: str = "") -> list[str]:
    """Return matching saved assignment IDs, ranked within this workspace."""
    return search_tasks(owner, q, course)


@router.post("/tasks/{task_id}/work")
def record_work(task_id: UUID, body: WorkEntry, owner: Owner) -> dict[str, int]:
    """Log completed minutes once, within the remaining estimate."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        entry = db.execute(
            "SELECT task,minutes FROM intake_work WHERE owner=? AND entry=?",
            (owner, str(body.entry_id)),
        ).fetchone()
        if entry:
            if tuple(entry) != (str(task_id), body.minutes):
                raise HTTPException(
                    409, "Work entry already used for a different update."
                )
            return {"logged_minutes": body.minutes}
        args = (owner, str(task_id))
        task = db.execute(
            "SELECT minutes FROM intake_tasks WHERE owner=? AND id=?", args
        ).fetchone()
        if task is None:
            raise HTTPException(404, "Assignment not found.")
        done = db.execute(
            "SELECT COALESCE(SUM(minutes),0) FROM intake_work WHERE owner=? AND task=?",
            args,
        ).fetchone()[0]
        if done + body.minutes > task[0]:
            raise HTTPException(
                409, "Remaining work changed. Refresh before logging progress."
            )
        db.execute(
            "INSERT INTO intake_work VALUES (?,?,?,?,?)",
            (
                owner,
                str(body.entry_id),
                str(task_id),
                body.minutes,
                datetime.now(UTC).isoformat(),
            ),
        )

    return {"logged_minutes": body.minutes}


def save_validated_plan(owner: str, request_id: UUID, sessions: list[Session]) -> int:
    """Archive a successful solver/validator result from trusted backend code."""
    for slot in sessions:
        if (
            slot.start.utcoffset() is None
            or slot.end.utcoffset() is None
            or slot.start.timestamp() >= slot.end.timestamp()
        ):
            raise ValueError("Plan sessions require ordered, offset-qualified times.")
    payload = json.dumps([v.model_dump(mode="json") for v in sessions], sort_keys=True)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT INTO intake_plans(owner,request,recorded,sessions) VALUES (?,?,?,?)"
            " ON CONFLICT(owner,request) DO NOTHING",
            (owner, str(request_id), datetime.now(UTC).isoformat(), payload),
        )
        row = db.execute(
            "SELECT version,sessions FROM intake_plans WHERE owner=? AND request=?",
            (owner, str(request_id)),
        ).fetchone()
        if row[1] != payload:
            raise ValueError("Plan request id already identifies a different snapshot.")
        return int(row[0])


@router.get("/workspace")
def read_workspace(owner: Owner) -> PlanningInputs:
    """Return the current browser workspace's saved planning inputs."""
    return planning_inputs(owner)


@router.post("/confirm")
def confirm(body: Confirmation, owner: Owner) -> Confirmed:
    """Atomically upsert reviewed tasks, converting deadlines to UTC.

    Raises:
        HTTPException: 422 for an invalid zone, an offset-qualified,
            DST-ambiguous or out-of-range deadline, or exceeding the
            workspace task limit.
    """
    try:
        tz = zone(body.timezone)
    except CalendarError as exc:
        raise HTTPException(422, str(exc)) from exc
    records = []
    for task in body.tasks:
        local = task.due
        if local.tzinfo is not None:
            raise HTTPException(
                422, "Use a local date and time in the selected time zone."
            )
        aware = local.replace(tzinfo=tz)
        # Wall-clock times that are skipped or repeated by a DST transition
        # have different offsets for fold=0 and fold=1.
        if aware.utcoffset() != aware.replace(fold=1).utcoffset():
            raise HTTPException(
                422,
                "Deadline falls in a skipped or repeated clock hour. "
                "Choose an unambiguous time.",
            )
        try:
            due = aware.astimezone(UTC).isoformat()
        except OverflowError as exc:
            raise HTTPException(
                422, "Choose a deadline within the supported date range."
            ) from exc
        records.append(
            (
                owner,
                str(task.id),
                task.title,
                task.course,
                due,
                body.timezone,
                task.minutes,
                task.priority,
                task.source,
                task.page,
                task.excerpt,
            )
        )
    with database() as db:
        # Take the write lock before counting so concurrent batches cannot
        # jointly exceed the limit.
        db.execute("BEGIN IMMEDIATE")
        existing = {
            r[0]
            for r in db.execute("SELECT id FROM intake_tasks WHERE owner=?", (owner,))
        }
        if len(existing | {r[1] for r in records}) > MAX_TASKS:
            raise HTTPException(
                422, f"A workspace supports up to {MAX_TASKS} confirmed tasks."
            )
        completed = dict(
            db.execute(
                "SELECT task,SUM(minutes) FROM intake_work WHERE owner=? GROUP BY task",
                (owner,),
            )
        )
        if any(r[6] < completed.get(r[1], 0) for r in records):
            raise HTTPException(409, "Estimate is below the work already completed.")
        db.executemany(
            "INSERT OR REPLACE INTO intake_tasks VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            records,
        )
    return {"confirmed": len(records)}


@router.post("/calendar")
def import_calendar(
    owner: Owner,
    start: Annotated[date, Form()],
    tz_name: Annotated[str, Form(alias="timezone")],
    file: Annotated[UploadFile, File()],
) -> Imported:
    """Replace this file's busy intervals with those in the 14-day window.

    Existing intervals from the same file name are only replaced after the new
    calendar parses successfully.
    """
    data = upload_bytes(file, ".ics", MAX_ICS_BYTES)
    try:
        spans = busy_intervals(data, start, tz_name)
    except CalendarError as exc:
        raise HTTPException(422, str(exc)) from exc
    source = filename(file)
    with database() as db:
        db.execute(
            "DELETE FROM intake_busy WHERE owner=? AND source=?", (owner, source)
        )
        db.execute(
            "INSERT OR REPLACE INTO intake_calendars VALUES (?,?,?,?)",
            (owner, source, start.isoformat(), tz_name),
        )
        db.executemany(
            "INSERT INTO intake_busy VALUES (?,?,?,?)",
            [(owner, source, s["start"], s["end"]) for s in spans],
        )
    return {"count": len(spans), "source": source}


app = FastAPI(title="Deadline Rescue · Intake")
app.include_router(router)
dist = Path(__file__).parent / "ui" / "dist"
if dist.exists():
    app.mount("/", StaticFiles(directory=dist, html=True))
