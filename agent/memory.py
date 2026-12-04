"""Workspace-scoped agent memory: chat turns, action log, decisions, proposals.

Everything is keyed by the trusted ``owner`` that the server derives from the
session; no query accepts an owner from the model. Decisions are short
summaries of what the agent or student settled (a plan version, a blocker, a
clarification). They are searchable with a per-query FTS5 index, mirroring
``intake.api.search_tasks``, so each turn can retrieve earlier constraints
instead of relying on raw chat history.
"""

import hashlib
import json
import math
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple
from uuid import uuid4

from pydantic import BaseModel, BeforeValidator, Field

from intake import lexical

from .sources import Citation

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_messages (
    owner TEXT NOT NULL, turn TEXT NOT NULL, role TEXT NOT NULL,
    content TEXT NOT NULL, created TEXT NOT NULL, citations TEXT);
CREATE INDEX IF NOT EXISTS messages_by_owner ON agent_messages(owner);
CREATE TABLE IF NOT EXISTS agent_actions (
    owner TEXT NOT NULL, turn TEXT NOT NULL, kind TEXT NOT NULL,
    name TEXT NOT NULL, status TEXT NOT NULL, summary TEXT NOT NULL,
    created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS actions_by_owner ON agent_actions(owner);
CREATE TABLE IF NOT EXISTS agent_decisions (
    owner TEXT NOT NULL, turn TEXT NOT NULL, kind TEXT NOT NULL,
    text TEXT NOT NULL, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS decisions_by_owner ON agent_decisions(owner);
CREATE TABLE IF NOT EXISTS agent_proposals (
    owner TEXT NOT NULL, id TEXT NOT NULL, turn TEXT NOT NULL,
    kind TEXT NOT NULL, summary TEXT NOT NULL, payload TEXT NOT NULL,
    status TEXT NOT NULL, created TEXT NOT NULL, claimed TEXT,
    PRIMARY KEY (owner, id));
CREATE TABLE IF NOT EXISTS agent_turns (owner TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS turns_by_owner ON agent_turns(owner, at);
CREATE INDEX IF NOT EXISTS turns_by_time ON agent_turns(at);
CREATE TABLE IF NOT EXISTS agent_key_checks (owner TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS key_checks_by_owner ON agent_key_checks(owner, at);
CREATE INDEX IF NOT EXISTS key_checks_by_time ON agent_key_checks(at);
CREATE TABLE IF NOT EXISTS agent_seen_findings (
    owner TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY (owner, digest));
"""

# Columns added after the first release, created on older databases in place.
_MIGRATIONS = (
    ("agent_proposals", "claimed", "TEXT"),
    # JSON list of the validated quotes shown under an assistant answer.
    ("agent_messages", "citations", "TEXT"),
)
# A proposal claimed for applying longer ago than this is assumed abandoned.
# bm25 weights for the decision lookup columns (turn, kind, text, created).
DECISION_WEIGHTS = (0.0, 1.0, 2.0, 0.0)
STALE_CLAIM = timedelta(minutes=10)

Role = Literal["user", "assistant"]
ActionKind = Literal["tool", "guardrail", "model", "proposal"]
ActionStatus = Literal["ok", "error", "rejected", "flagged", "applied", "dismissed"]
ProposalStatus = Literal["pending", "applying", "applied", "dismissed"]
SUMMARY_CHARS = 500


class _RateTable(NamedTuple):
    """The fixed statements for one rate-limit table (no SQL is built at runtime)."""

    prune: str
    select: str
    insert: str


_TURNS = _RateTable(
    "DELETE FROM agent_turns WHERE at<=?",
    "SELECT at FROM agent_turns WHERE at>?",
    "INSERT INTO agent_turns VALUES (?,?)",
)
_KEY_CHECKS = _RateTable(
    "DELETE FROM agent_key_checks WHERE at<=?",
    "SELECT at FROM agent_key_checks WHERE at>?",
    "INSERT INTO agent_key_checks VALUES (?,?)",
)

# Proposal kinds whose effects add up, so a newer one never replaces an older
# one: two pending progress logs record two separate sessions of work.
ADDITIVE_KINDS = frozenset({"log_progress"})


def _clip(value: object) -> object:
    """Shorten long summaries instead of rejecting them."""
    if isinstance(value, str) and len(value) > SUMMARY_CHARS:
        return value[: SUMMARY_CHARS - 1] + "…"
    return value


# Log and proposal summaries are display text; overlong ones are truncated.
Summary = Annotated[str, BeforeValidator(_clip)]


class Refusal(NamedTuple):
    """Why a chat turn was not admitted and how long to wait."""

    wait: int
    # True when a server-wide limit, not the workspace's own, is full.
    shared: bool


class ChatMessage(BaseModel):
    """One visible chat message."""

    turn: str
    role: Role
    content: str
    created: datetime
    citations: list[Citation] = []


class ActionEntry(BaseModel):
    """One line in the student-visible action log."""

    turn: str
    kind: ActionKind
    name: str
    status: ActionStatus
    summary: Summary
    created: datetime


class Decision(BaseModel):
    """A settled outcome that later turns can retrieve."""

    turn: str
    kind: str
    text: str
    created: datetime


class Proposal(BaseModel):
    """A change the agent suggested that only the student can apply."""

    id: str = Field(default_factory=lambda: uuid4().hex)
    turn: str
    kind: str
    summary: Summary
    payload: dict[str, Any]
    status: ProposalStatus = "pending"
    created: datetime


class AgentStore:
    """SQLite storage for agent memory in one database file."""

    def __init__(self, path: Path) -> None:
        """Use the caller's agent database path."""
        self.path = path
        self._migrated = False

    @contextmanager
    def _database(self) -> Iterator[sqlite3.Connection]:
        """Open one transaction and release the connection on exit."""
        with closing(sqlite3.connect(self.path, timeout=10)) as database, database:
            database.executescript(_SCHEMA)
            if not self._migrated:
                _migrate(database)
                self._migrated = True
            database.row_factory = sqlite3.Row
            yield database

    def add_message(
        self, owner: str, turn: str, role: Role, content: str, now: datetime
    ) -> None:
        """Append one chat message."""
        self._insert_message(owner, (turn, role, content, now), None)

    def add_answer(
        self,
        owner: str,
        turn: str,
        content: str,
        now: datetime,
        citations: Sequence[Citation],
    ) -> None:
        """Append an assistant message with the validated quotes shown under it."""
        stored = json.dumps([c.model_dump() for c in citations]) if citations else None
        self._insert_message(owner, (turn, "assistant", content, now), stored)

    def _insert_message(
        self,
        owner: str,
        message: tuple[str, Role, str, datetime],
        citations: str | None,
    ) -> None:
        """Insert one ``agent_messages`` row; ``citations`` is stored JSON."""
        turn, role, content, now = message
        with self._database() as database:
            database.execute(
                "INSERT INTO agent_messages(owner,turn,role,content,created,citations)"
                " VALUES (?,?,?,?,?,?)",
                (owner, turn, role, content, now.isoformat(), citations),
            )

    def messages(self, owner: str, limit: int = 50) -> list[ChatMessage]:
        """Return the owner's most recent messages, oldest first."""
        with self._database() as database:
            rows = database.execute(
                "SELECT turn, role, content, created, citations FROM agent_messages"
                " WHERE owner=? ORDER BY rowid DESC LIMIT ?",
                (owner, limit),
            ).fetchall()
        return [_message(row) for row in reversed(rows)]

    def add_action(self, owner: str, entry: ActionEntry) -> ActionEntry:
        """Append one action-log entry and return it."""
        with self._database() as database:
            database.execute(
                "INSERT INTO agent_actions VALUES (?,?,?,?,?,?,?)",
                (
                    owner,
                    entry.turn,
                    entry.kind,
                    entry.name,
                    entry.status,
                    entry.summary,
                    entry.created.isoformat(),
                ),
            )
        return entry

    def actions(self, owner: str, limit: int = 100) -> list[ActionEntry]:
        """Return the owner's most recent action-log entries, oldest first."""
        with self._database() as database:
            rows = database.execute(
                "SELECT turn, kind, name, status, summary, created FROM agent_actions"
                " WHERE owner=? ORDER BY rowid DESC LIMIT ?",
                (owner, limit),
            ).fetchall()
        return [ActionEntry.model_validate(dict(row)) for row in reversed(rows)]

    def add_decision(
        self, owner: str, turn: str, kind: str, text: str, now: datetime
    ) -> None:
        """Record a settled outcome for later retrieval."""
        with self._database() as database:
            database.execute(
                "INSERT INTO agent_decisions VALUES (?,?,?,?,?)",
                (owner, turn, kind, text[:1000], now.isoformat()),
            )

    def recent_decisions(self, owner: str, limit: int = 5) -> list[Decision]:
        """Return the owner's latest decisions, newest first."""
        with self._database() as database:
            rows = database.execute(
                "SELECT turn, kind, text, created FROM agent_decisions"
                " WHERE owner=? ORDER BY rowid DESC LIMIT ?",
                (owner, limit),
            ).fetchall()
        return [Decision.model_validate(dict(row)) for row in rows]

    def search_decisions(
        self, owner: str, query: str, limit: int = 5
    ) -> list[Decision]:
        """Rank the owner's decisions against ``query``, best first.

        Uses :func:`intake.lexical.ranked_rowids` (OR-matching with a relevance
        floor), so student text never reaches the FTS query language and the
        temporary index only ever holds this owner's rows.
        """
        if not lexical.terms(query):
            return []
        with self._database() as database:
            database.execute(
                "CREATE VIRTUAL TABLE temp.lookup USING fts5("
                "turn UNINDEXED, kind, text, created UNINDEXED,"
                f"tokenize='{lexical.TOKENIZER}')"
            )
            database.execute(
                "INSERT INTO lookup SELECT turn, kind, text, created"
                " FROM agent_decisions WHERE owner=?",
                (owner,),
            )
            rowids = lexical.ranked_rowids(database, query, DECISION_WEIGHTS, limit)
            rows = {
                r["rowid"]: r
                for r in database.execute(
                    "SELECT rowid, turn, kind, text, created FROM lookup"
                )
            }
        return [
            Decision(**{k: rows[i][k] for k in ("turn", "kind", "text", "created")})
            for i in rowids
        ]

    def add_proposal(self, owner: str, proposal: Proposal) -> Proposal:
        """Store a pending proposal and return it."""
        with self._database() as database:
            database.execute(
                "INSERT INTO agent_proposals"
                " (owner, id, turn, kind, summary, payload, status, created)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (
                    owner,
                    proposal.id,
                    proposal.turn,
                    proposal.kind,
                    proposal.summary,
                    json.dumps(proposal.payload, sort_keys=True),
                    proposal.status,
                    proposal.created.isoformat(),
                ),
            )
        return proposal

    def proposal(self, owner: str, proposal_id: str) -> Proposal | None:
        """Read one of the owner's proposals."""
        with self._database() as database:
            row = database.execute(
                "SELECT id, turn, kind, summary, payload, status, created"
                " FROM agent_proposals WHERE owner=? AND id=?",
                (owner, proposal_id),
            ).fetchone()
        return None if row is None else _proposal(row)

    def proposals(
        self, owner: str, status: ProposalStatus = "pending"
    ) -> list[Proposal]:
        """Return the owner's proposals with ``status``, oldest first."""
        with self._database() as database:
            rows = database.execute(
                "SELECT id, turn, kind, summary, payload, status, created"
                " FROM agent_proposals WHERE owner=? AND status=? ORDER BY rowid",
                (owner, status),
            ).fetchall()
        return [_proposal(row) for row in rows]

    def settled_proposals(self, owner: str, limit: int = 5) -> list[Proposal]:
        """Return the owner's newest applied or dismissed proposals, newest first."""
        with self._database() as database:
            rows = database.execute(
                "SELECT id, turn, kind, summary, payload, status, created"
                " FROM agent_proposals WHERE owner=?"
                " AND status IN ('applied', 'dismissed')"
                " ORDER BY rowid DESC LIMIT ?",
                (owner, limit),
            ).fetchall()
        return [_proposal(row) for row in rows]

    def _transition(
        self, owner: str, proposal_id: str, old: ProposalStatus, new: ProposalStatus
    ) -> bool:
        """Atomically move a proposal from ``old`` to ``new``; False if not ``old``."""
        with self._database() as database:
            cursor = database.execute(
                "UPDATE agent_proposals SET status=?"
                " WHERE owner=? AND id=? AND status=?",
                (new, owner, proposal_id, old),
            )
            return cursor.rowcount == 1

    def claim_proposal(
        self, owner: str, proposal_id: str, *, now: datetime | None = None
    ) -> bool:
        """Reserve a pending proposal for applying, so it takes effect once.

        The claim time (``now``, default the current UTC time) lets
        :meth:`recover_stale_claims` release a claim whose apply never finished.
        """
        stamp = (now or datetime.now(UTC)).isoformat()
        with self._database() as database:
            cursor = database.execute(
                "UPDATE agent_proposals SET status='applying', claimed=?"
                " WHERE owner=? AND id=? AND status='pending'",
                (stamp, owner, proposal_id),
            )
            return cursor.rowcount == 1

    def recover_stale_claims(
        self, owner: str, now: datetime, older_than: timedelta = STALE_CLAIM
    ) -> int:
        """Return proposals stuck in ``applying`` (for example after a crash).

        A claim older than ``older_than``, or one without a claim time from
        before claim times were stored, goes back to pending. Returns how many.
        """
        cutoff = (now - older_than).isoformat()
        with self._database() as database:
            cursor = database.execute(
                "UPDATE agent_proposals SET status='pending', claimed=NULL"
                " WHERE owner=? AND status='applying'"
                " AND (claimed IS NULL OR claimed<?)",
                (owner, cutoff),
            )
            return cursor.rowcount

    def supersede(self, owner: str, newer: Proposal) -> list[Proposal]:
        """Dismiss older pending proposals that ``newer`` fully replaces.

        An older proposal is replaced when it has the same kind and task and
        every field it changes is changed by ``newer`` too, so applying both
        could only leave ``newer``'s values. Progress logs (which add up,
        ``ADDITIVE_KINDS``) and proposals without a ``task_id`` (limit
        changes) are never superseded, and an older edit that also changes a
        field ``newer`` leaves alone stays pending. The read and the dismissal
        run in one immediate transaction, so a proposal claimed for applying
        meanwhile is never reported as dismissed. Returns the dismissed ones.
        """
        task_id = newer.payload.get("task_id")
        if task_id is None or newer.kind in ADDITIVE_KINDS:
            return []
        fields = set(newer.payload) - {"task_id", "revision"}
        with self._database() as database:
            database.execute("BEGIN IMMEDIATE")
            rows = [
                row
                for row in database.execute(
                    "SELECT id, turn, kind, summary, payload, status, created"
                    " FROM agent_proposals WHERE owner=? AND kind=?"
                    " AND status='pending' AND id<>?"
                    " AND json_extract(payload, '$.task_id')=? ORDER BY rowid",
                    (owner, newer.kind, newer.id, str(task_id)),
                )
                if set(json.loads(row["payload"])) - {"task_id", "revision"} <= fields
            ]
            database.executemany(
                "UPDATE agent_proposals SET status='dismissed'"
                " WHERE owner=? AND id=? AND status='pending'",
                [(owner, row["id"]) for row in rows],
            )
        return [
            _proposal(row).model_copy(update={"status": "dismissed"}) for row in rows
        ]

    def first_sightings(self, owner: str, items: Sequence[str]) -> list[str]:
        """Return the items this owner has not been shown before, and record them.

        Items are remembered by a SHA-256 digest, so saved text that was
        flagged once is not flagged again on every later turn. Clearing the
        owner's memory forgets them.
        """
        new: list[str] = []
        with self._database() as database:
            for item in dict.fromkeys(items):
                digest = hashlib.sha256(item.encode()).hexdigest()
                cursor = database.execute(
                    "INSERT OR IGNORE INTO agent_seen_findings VALUES (?,?)",
                    (owner, digest),
                )
                if cursor.rowcount == 1:
                    new.append(item)
        return new

    def open_clarification(self, owner: str) -> str | None:
        """Return the question the latest assistant message asked, if any.

        A clarification is open while the assistant's question is the newest
        message, so the next student message is its answer.
        """
        with self._database() as database:
            last = database.execute(
                "SELECT turn, role FROM agent_messages WHERE owner=?"
                " ORDER BY rowid DESC LIMIT 1",
                (owner,),
            ).fetchone()
            if last is None or last["role"] != "assistant":
                return None
            row = database.execute(
                "SELECT text FROM agent_decisions WHERE owner=? AND turn=?"
                " AND kind='clarification' ORDER BY rowid DESC LIMIT 1",
                (owner, last["turn"]),
            ).fetchone()
        return None if row is None else str(row["text"])

    def flagged_turns(self, owner: str) -> set[str]:
        """Return the owner's turns in which a guardrail flagged untrusted text."""
        with self._database() as database:
            rows = database.execute(
                "SELECT DISTINCT turn FROM agent_actions"
                " WHERE owner=? AND kind='guardrail'",
                (owner,),
            ).fetchall()
        return {str(row["turn"]) for row in rows}

    def release_proposal(self, owner: str, proposal_id: str) -> bool:
        """Return a claimed proposal to pending after a failed apply."""
        return self._transition(owner, proposal_id, "applying", "pending")

    def finish_proposal(self, owner: str, proposal_id: str) -> bool:
        """Mark a claimed proposal as applied."""
        return self._transition(owner, proposal_id, "applying", "applied")

    def retire_proposal(self, owner: str, proposal_id: str) -> bool:
        """Dismiss a claimed proposal whose task changed, so it is not re-applied."""
        return self._transition(owner, proposal_id, "applying", "dismissed")

    def dismiss_proposal(self, owner: str, proposal_id: str) -> bool:
        """Dismiss a pending proposal; False if it was claimed or settled."""
        return self._transition(owner, proposal_id, "pending", "dismissed")

    def admit_turn(
        self,
        owner: str,
        now: datetime,
        limits: Sequence[tuple[timedelta, int]],
        *,
        global_limits: Sequence[tuple[timedelta, int]] = (),
    ) -> Refusal | None:
        """Record a chat turn if every ``(window, limit)`` allows it.

        See :meth:`_admit`; chat turns are counted in ``agent_turns``.
        """
        return self._admit(_TURNS, owner, now, limits, global_limits)

    def admit_key_check(
        self,
        owner: str,
        now: datetime,
        limits: Sequence[tuple[timedelta, int]],
        *,
        global_limits: Sequence[tuple[timedelta, int]] = (),
    ) -> Refusal | None:
        """Record a key test if every ``(window, limit)`` allows it.

        Key tests are counted apart from chat turns (``agent_key_checks``), so
        testing a key never uses up the chat allowance. ``global_limits`` count
        every owner's tests together, so a client that drops its cookie still
        cannot use the server as an unlimited key checker.
        """
        return self._admit(_KEY_CHECKS, owner, now, limits, global_limits)

    def _admit(
        self,
        sql: _RateTable,
        owner: str,
        now: datetime,
        limits: Sequence[tuple[timedelta, int]],
        global_limits: Sequence[tuple[timedelta, int]],
    ) -> Refusal | None:
        """Record one event if every ``(window, limit)`` allows it.

        ``limits`` count the owner's own turns; ``global_limits`` count every
        owner's turns together (a server-wide cap on provider quota). Returns
        None when the turn is admitted, or a :class:`Refusal` with the whole
        seconds until the fullest window has room again. The check and the
        insert run in one immediate transaction, so concurrent requests cannot
        both take the last slot. Rejected turns are not recorded, and rows
        older than the longest window are pruned.
        """
        stamp = now.timestamp()
        windows = [(w, n, True) for w, n in limits]
        windows += [(w, n, False) for w, n in global_limits]
        longest = max(window for window, _, _ in windows).total_seconds()
        wait = 0.0
        shared = False
        with self._database() as database:
            database.execute("BEGIN IMMEDIATE")
            # No window looks further back than ``longest``, so every owner's
            # older rows are pruned; rotating cookies cannot grow the table.
            database.execute(sql.prune, (stamp - longest,))
            for window, limit, own in windows:
                seconds = window.total_seconds()
                query = sql.select
                params: tuple[object, ...] = (stamp - seconds,)
                if own:
                    query += " AND owner=?"
                    params += (owner,)
                times = [
                    row[0] for row in database.execute(query + " ORDER BY at", params)
                ]
                if len(times) >= limit:
                    # The turn that frees a slot is the limit-th most recent.
                    free = times[len(times) - limit] + seconds - stamp
                    if free > wait:
                        wait, shared = free, not own
            if wait > 0:
                return Refusal(max(1, math.ceil(wait)), shared)
            database.execute(sql.insert, (owner, stamp))
        return None

    def clear(self, owner: str) -> None:
        """Delete all of the owner's chat memory, log entries and proposals.

        Chat-turn rate-limit rows (``agent_turns``) are kept, so a signed-in
        user, whose owner is stable, cannot reset the turn allowance this way.
        """
        with self._database() as database:
            database.execute("DELETE FROM agent_messages WHERE owner=?", (owner,))
            database.execute("DELETE FROM agent_actions WHERE owner=?", (owner,))
            database.execute("DELETE FROM agent_decisions WHERE owner=?", (owner,))
            database.execute("DELETE FROM agent_proposals WHERE owner=?", (owner,))
            database.execute("DELETE FROM agent_seen_findings WHERE owner=?", (owner,))


def _migrate(database: sqlite3.Connection) -> None:
    """Add columns that older agent databases are missing."""
    for table, column, kind in _MIGRATIONS:
        columns = {row[1] for row in database.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            database.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def _message(row: sqlite3.Row) -> ChatMessage:
    """Decode a chat message row; ``citations`` is NULL for most messages."""
    data = dict(row)
    data["citations"] = json.loads(data["citations"] or "[]")
    return ChatMessage.model_validate(data)


def _proposal(row: sqlite3.Row) -> Proposal:
    """Decode a proposal row."""
    data = dict(row)
    data["payload"] = json.loads(data["payload"])
    return Proposal.model_validate(data)
