"""Mount router in the team FastAPI app. The standalone app also serves the built UI.

Endpoints live under ``/api/intake`` (see ``intake/README.md`` for the table).
Confirmed tasks and busy intervals are stored per *workspace* in SQLite:

* ``intake_tasks`` - one row per (owner, candidate UUID); ``due`` is UTC ISO
  8601 and ``timezone`` records the zone the student confirmed it in.
* ``intake_busy`` - half-open UTC intervals keyed by (owner, source file).

``owner`` comes from the :func:`workspace` dependency, which the team app is
expected to override with its authenticated user identifier.
"""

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
    """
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


class SavedBusy(BusyInterval):
    """A stored busy interval and the calendar file it came from."""

    source: str


class PlanningInputs(TypedDict):
    """Everything the scheduler needs for one workspace."""

    tasks: list[SavedTask]
    busy: list[SavedBusy]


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
        tasks = db.execute(
            "SELECT id, title, course, due, timezone, minutes, priority, source,"
            " page, excerpt FROM intake_tasks WHERE owner=? ORDER BY due, title",
            (owner,),
        )
        # Rows mirror the SELECT column lists and the column types in SCHEMA.
        saved = cast("list[SavedTask]", [dict(row) for row in tasks])
        spans = db.execute(
            "SELECT source, start, end FROM intake_busy WHERE owner=?"
            " ORDER BY start, end",
            (owner,),
        )
        busy = cast("list[SavedBusy]", [dict(row) for row in spans])
        return {"tasks": saved, "busy": busy}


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
