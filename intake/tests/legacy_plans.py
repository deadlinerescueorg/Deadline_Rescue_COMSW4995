"""Write rows into the legacy ``intake_plans`` table, as old releases did.

Nothing in the application writes this table any more, but it is still read
into plan history, so tests need a way to create such rows.
"""

import json
from datetime import UTC, datetime
from uuid import UUID

from intake.api import Session, database


def write_legacy_plan(owner: str, request_id: UUID, sessions: list[Session]) -> int:
    """Insert one legacy plan snapshot for ``owner`` and return its version."""
    payload = json.dumps([s.model_dump(mode="json") for s in sessions], sort_keys=True)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute(
            "INSERT INTO intake_plans(owner,request,recorded,sessions)"
            " VALUES (?,?,?,?)",
            (owner, str(request_id), datetime.now(UTC).isoformat(), payload),
        )
        return int(cursor.lastrowid or 0)
