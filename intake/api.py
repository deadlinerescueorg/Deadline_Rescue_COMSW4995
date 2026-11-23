"""Mount router in the team FastAPI app. The standalone app also serves the built UI."""

import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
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

from .calendars import busy_intervals, zone
from .documents import extract, pdf_pages

router = APIRouter(prefix="/api/intake")
Short = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


@contextmanager
def database():
    conn = sqlite3.connect(os.getenv("DEADLINE_DB", "deadline.sqlite3"), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS intake_tasks (
                owner TEXT, id TEXT, title TEXT, course TEXT, due TEXT, timezone TEXT,
                minutes INTEGER, priority TEXT, source TEXT, page INTEGER, excerpt TEXT,
                PRIMARY KEY(owner,id));
            CREATE TABLE IF NOT EXISTS intake_busy (
                owner TEXT, source TEXT, start TEXT, end TEXT,
                PRIMARY KEY(owner,source,start,end));
            """)
            yield conn
    finally:
        conn.close()


def workspace(response: Response, dr_workspace: Annotated[str | None, Cookie()] = None):
    import re

    if dr_workspace and re.fullmatch(r"[A-Za-z0-9_-]{43}", dr_workspace):
        return dr_workspace
    token = secrets.token_urlsafe(32)
    response.set_cookie(
        "dr_workspace",
        token,
        httponly=True,
        samesite="strict",
        secure=os.getenv("COOKIE_SECURE") == "1",
        max_age=86400 * 30,
    )
    return token


Owner = Annotated[str, Depends(workspace)]


class Instructions(BaseModel):
    text: str = Field(min_length=1, max_length=80_000)


class Task(BaseModel):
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
    tasks: list[Task] = Field(min_length=1, max_length=30)
    timezone: Short


@router.post("/parse/text")
def parse_text(body: Instructions):
    return extract([body.text], "Pasted instructions")


def upload_bytes(file, suffix, limit):
    if not (file.filename or "").lower().endswith(suffix):
        raise HTTPException(422, f"Choose a {suffix} file.")
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"File exceeds {limit // 1024} KiB.")
    return data


def filename(file):
    return (file.filename or "Upload").replace("\\", "/").split("/")[-1][:200]


@router.post("/parse/pdf")
def parse_pdf(file: UploadFile = File()):
    data = upload_bytes(file, ".pdf", 5 * 1024 * 1024)
    try:
        return extract(pdf_pages(data), filename(file))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def planning_inputs(owner):
    with database() as db:
        tasks = db.execute(
            "SELECT id,title,course,due,timezone,minutes,priority,source,page,excerpt FROM intake_tasks WHERE owner=? ORDER BY due,title",
            (owner,),
        )
        saved = [dict(row) for row in tasks]
        spans = db.execute(
            "SELECT source,start,end FROM intake_busy WHERE owner=? ORDER BY start,end",
            (owner,),
        )
        return {"tasks": saved, "busy": [dict(row) for row in spans]}


@router.get("/workspace")
def read_workspace(owner: Owner):
    return planning_inputs(owner)


@router.post("/confirm")
def confirm(body: Confirmation, owner: Owner):
    try:
        tz = zone(body.timezone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    records = []
    for task in body.tasks:
        local = task.due
        if local.tzinfo is not None:
            raise HTTPException(
                422, "Use a local date and time in the selected time zone."
            )
        aware = local.replace(tzinfo=tz)
        if aware.utcoffset() != aware.replace(fold=1).utcoffset():
            raise HTTPException(
                422,
                "Deadline falls in a skipped or repeated clock hour. Choose an unambiguous time.",
            )
        records.append(
            (
                owner,
                str(task.id),
                task.title,
                task.course,
                aware.astimezone(timezone.utc).isoformat(),
                body.timezone,
                task.minutes,
                task.priority,
                task.source,
                task.page,
                task.excerpt,
            )
        )
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = {
            r[0]
            for r in db.execute("SELECT id FROM intake_tasks WHERE owner=?", (owner,))
        }
        if len(existing | {r[1] for r in records}) > 30:
            raise HTTPException(422, "A workspace supports up to 30 confirmed tasks.")
        db.executemany(
            "INSERT OR REPLACE INTO intake_tasks VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            records,
        )
    return {"confirmed": len(records)}


@router.post("/calendar")
def import_calendar(
    owner: Owner,
    start: date = Form(),
    timezone: str = Form(),
    file: UploadFile = File(),
):
    data = upload_bytes(file, ".ics", 1024 * 1024)
    try:
        spans = busy_intervals(data, start, timezone)
    except (ValueError, OverflowError) as exc:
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
