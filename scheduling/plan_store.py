"""Persist versioned scheduling drafts and their explicit approvals."""

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from pydantic import TypeAdapter

from .constraints import StudentConstraints
from .export import StoredPlanVersion
from .models import ScheduleRequest, Session, as_utc
from .validation import validate_schedule

_SCHEMA = """
CREATE TABLE IF NOT EXISTS plan_versions (
    owner TEXT NOT NULL,
    version_id TEXT NOT NULL,
    snapshot BLOB NOT NULL,
    approved_at TEXT,
    PRIMARY KEY (owner, version_id)
);
CREATE TABLE IF NOT EXISTS workspace_constraints (
    owner TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
"""
_PLAN_TYPE: TypeAdapter[StoredPlanVersion] = TypeAdapter(StoredPlanVersion)


class PlanStore:
    """SQLite storage for workspace-bound plan versions."""

    def __init__(self, path: Path) -> None:
        """Use the caller's scheduling database path."""
        self.path = path

    @contextmanager
    def _database(self) -> Iterator[sqlite3.Connection]:
        """Open one transaction and release the connection on exit."""
        with closing(sqlite3.connect(self.path, timeout=10)) as database, database:
            database.executescript(_SCHEMA)
            yield database

    def create_draft(
        self,
        owner: str,
        request: ScheduleRequest,
        sessions: Sequence[Session],
        *,
        titles: Mapping[str, str],
        input_revision: str | None = None,
    ) -> StoredPlanVersion:
        """Save a new independently validated version for the trusted owner."""
        if not owner.strip():
            raise ValueError("A workspace is required before saving a draft.")
        plan = StoredPlanVersion(
            owner,
            uuid4().hex,
            request,
            tuple(sessions),
            tuple(sorted(titles.items())),
            input_revision=input_revision,
        )
        if validate_schedule(plan.request, plan.sessions):
            raise ValueError("The draft failed independent validation.")
        snapshot = _PLAN_TYPE.dump_json(
            plan,
            exclude={
                "approved_at": True,
                "request": {
                    "window_start",
                    "window_end",
                    "_day_boundaries",
                    "_completed_work",
                },
            },
        )
        with self._database() as database:
            database.execute(
                "INSERT INTO plan_versions (owner, version_id, snapshot)"
                " VALUES (?, ?, ?)",
                (owner, plan.version_id, snapshot),
            )
        return plan

    def get(self, owner: str, version_id: str) -> StoredPlanVersion | None:
        """Read the exact version scoped to the trusted owner."""
        with self._database() as database:
            return _read_version(database, owner, version_id)

    def history(self, owner: str) -> list[StoredPlanVersion]:
        """Read all of this workspace's immutable snapshots, newest first."""
        with self._database() as database:
            rows = database.execute(
                "SELECT version_id,snapshot,approved_at FROM plan_versions "
                "WHERE owner=? ORDER BY rowid DESC",
                (owner,),
            )
            return [_restore_version(owner, *row) for row in rows]

    def latest_approved(self, owner: str) -> StoredPlanVersion | None:
        """Read the owner's latest approval, using draft order for timestamp ties."""
        with self._database() as database:
            row = database.execute(
                "SELECT version_id, snapshot, approved_at FROM plan_versions"
                " WHERE owner = ? AND approved_at IS NOT NULL"
                " ORDER BY approved_at DESC, rowid DESC LIMIT 1",
                (owner,),
            ).fetchone()
        if row is None:
            return None
        version_id, snapshot, stamp = row
        return _restore_version(owner, version_id, snapshot, stamp)

    def approve(
        self, owner: str, version_id: str, approved_at: datetime
    ) -> StoredPlanVersion:
        """Record explicit approval once, preserving an existing timestamp."""
        approved_at = as_utc(approved_at)
        with self._database() as database:
            database.execute("BEGIN IMMEDIATE")
            plan = _read_version(database, owner, version_id)
            if plan is None:
                raise LookupError("The requested plan version is unavailable.")
            if validate_schedule(plan.request, plan.sessions):
                raise ValueError("The requested plan failed independent validation.")
            if plan.approved_at is not None:
                return plan
            database.execute(
                "UPDATE plan_versions SET approved_at = ?"
                " WHERE owner = ? AND version_id = ?",
                (approved_at.isoformat(), owner, version_id),
            )
            return replace(plan, approved_at=approved_at)

    def constraints(self, owner: str) -> StudentConstraints | None:
        """Read the owner's declared constraints, or None if never saved."""
        with self._database() as database:
            row = database.execute(
                "SELECT data FROM workspace_constraints WHERE owner = ?", (owner,)
            ).fetchone()
        return None if row is None else StudentConstraints.model_validate_json(row[0])

    def save_constraints(
        self, owner: str, constraints: StudentConstraints
    ) -> StudentConstraints:
        """Replace the owner's declared constraints as one unit."""
        if not owner.strip():
            raise ValueError("A workspace is required before saving constraints.")
        with self._database() as database:
            database.execute(
                "INSERT INTO workspace_constraints (owner, data) VALUES (?, ?)"
                " ON CONFLICT(owner) DO UPDATE SET data = excluded.data",
                (owner, constraints.model_dump_json()),
            )
        return constraints


def _read_version(
    database: sqlite3.Connection, owner: str, version_id: str
) -> StoredPlanVersion | None:
    """Restore a stored snapshot and its persisted approval."""
    row = database.execute(
        "SELECT snapshot, approved_at FROM plan_versions"
        " WHERE owner = ? AND version_id = ?",
        (owner, version_id),
    ).fetchone()
    if row is None:
        return None
    snapshot, stamp = row
    return _restore_version(owner, version_id, snapshot, stamp)


def _restore_version(
    owner: str, version_id: str, snapshot: bytes, stamp: str | None
) -> StoredPlanVersion:
    """Decode the version and verify that it belongs to the requested owner."""
    plan = _PLAN_TYPE.validate_json(snapshot)
    if (plan.owner, plan.version_id) != (owner, version_id):
        raise ValueError("The stored plan identity is inconsistent.")
    approved_at = as_utc(datetime.fromisoformat(stamp)) if stamp is not None else None
    return replace(plan, approved_at=approved_at)
