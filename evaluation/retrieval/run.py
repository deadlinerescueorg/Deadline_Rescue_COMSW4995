"""Offline retrieval evaluation for the chat agent's keyword search.

Seeds the workspaces in :mod:`.fixtures` on temporary databases through the
real code paths (``POST /api/intake/confirm`` for assignments and
``AgentStore.add_decision`` for decisions), then runs every labeled query in
:mod:`.queries`:

* ``tasks`` queries call ``intake.api.search_tasks`` with the raw text, as the
  ``search_memory`` tool does;
* ``decisions`` queries call ``AgentStore.search_decisions`` with the raw text,
  as ``agent/loop.py`` does with the student's message every turn.

Both are scored against the gold keys with the metrics in :mod:`.metrics`. No
network, no model, no change to the retrieval code. Run from the repository
root::

    python -m evaluation.retrieval --output evaluation/retrieval/results.json
"""

import argparse
import hashlib
import json
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from agent.api import app
from agent.memory import AgentStore
from intake.api import COOKIE_NAME, search_tasks

from .fixtures import WORKSPACES, Workspace, task_id
from .metrics import Scored, summarize
from .queries import QUERIES, QUERY_TYPES, Query

BASE = "/api/intake"
ZONE = "America/New_York"
# The agent keeps this many results per search (``search_memory`` and the
# per-turn decision lookup both cap at five).
TOP_K = 5
FIRST_DUE = datetime(2027, 3, 1, 23, 59, tzinfo=UTC).replace(tzinfo=None)
SPLITS = ("tune", "check")
NOW = datetime(2027, 2, 1, 12, 0, tzinfo=UTC)


def split_of(query_id: str) -> str:
    """Assign a query to the ``tune`` or ``check`` half, deterministically.

    The parity of the first byte of ``sha256(query_id)`` decides, so the split
    does not depend on query order, text, or labels. Retrieval design choices
    are made on the ``tune`` half only; the ``check`` half is the honest number.
    """
    return "tune" if hashlib.sha256(query_id.encode()).digest()[0] % 2 == 0 else "check"


def seed(store: AgentStore, workspace: Workspace) -> None:
    """Confirm the workspace's assignments over HTTP and save its decisions."""
    # A fresh client per workspace so cookies from earlier ones cannot mix in.
    client = TestClient(app, cookies={COOKIE_NAME: workspace.owner})
    tasks: list[dict[str, Any]] = [
        {
            "id": str(task_id(a.key)),
            "title": a.title,
            "course": a.course,
            "due": (FIRST_DUE + timedelta(days=3 * i)).isoformat(),
            "minutes": 120,
            "priority": "normal",
            "source": "syllabus.pdf",
            "page": 1,
            "excerpt": a.excerpt,
        }
        for i, a in enumerate(workspace.assignments)
    ]
    response = client.post(f"{BASE}/confirm", json={"timezone": ZONE, "tasks": tasks})
    if response.is_error:
        raise RuntimeError(f"confirm failed for {workspace.name}: {response.text}")
    for decision in workspace.decisions:
        store.add_decision(
            workspace.owner, decision.key, decision.kind, decision.text, NOW
        )


# Task id (as stored) back to its fixture key; built once so that the timed
# search measures retrieval only.
KEY_BY_ID = {str(task_id(a.key)): a.key for w in WORKSPACES for a in w.assignments}


def retrieve(query: Query, owner: str, store: AgentStore) -> tuple[str, ...]:
    """Return the ranked record keys for ``query``, top ``TOP_K`` only."""
    if query.surface == "decisions":
        return tuple(d.turn for d in store.search_decisions(owner, query.text, TOP_K))
    return tuple(KEY_BY_ID[i] for i in search_tasks(owner, query.text)[:TOP_K])


def evaluate() -> dict[str, Any]:
    """Seed every workspace on temp databases and score all queries."""
    owners = {w.name: w.owner for w in WORKSPACES}
    per_query: list[dict[str, Any]] = []
    scored: list[tuple[Query, Scored]] = []
    with (
        tempfile.TemporaryDirectory() as directory,
        # Blank the identity header so seeding uses the workspace cookie even
        # when the caller's environment enables sign-in.
        patch.dict(
            "os.environ",
            DEADLINE_DB=str(Path(directory) / "eval.db"),
            DEADLINE_IDENTITY_HEADER="",
        ),
    ):
        store = AgentStore(Path(directory) / "agent.db")
        for workspace in WORKSPACES:
            seed(store, workspace)
        for query in QUERIES:
            start = time.perf_counter()
            ranked = retrieve(query, owners[query.workspace], store)
            latency = (time.perf_counter() - start) * 1000
            outcome = Scored(ranked, frozenset(query.gold), latency)
            scored.append((query, outcome))
            per_query.append(
                {
                    "id": query.id,
                    "workspace": query.workspace,
                    "type": query.type,
                    "split": split_of(query.id),
                    "surface": query.surface,
                    "query": query.text,
                    "gold": list(query.gold),
                    "returned": list(ranked),
                    "latency_ms": round(latency, 3),
                }
            )
    groups: dict[str, list[Scored]] = defaultdict(list)
    for query, outcome in scored:
        groups[query.type].append(outcome)
    halves: dict[str, list[Scored]] = defaultdict(list)
    half_types: dict[tuple[str, str], list[Scored]] = defaultdict(list)
    for query, outcome in scored:
        half = split_of(query.id)
        halves[half].append(outcome)
        half_types[(half, query.type)].append(outcome)
    return {
        "top_k": TOP_K,
        "workspaces": {
            w.name: {
                "assignments": len(w.assignments),
                "courses": len({a.course for a in w.assignments}),
                "decisions": len(w.decisions),
            }
            for w in WORKSPACES
        },
        "overall": summarize([outcome for _, outcome in scored]),
        "by_type": {t: summarize(groups[t]) for t in QUERY_TYPES},
        "by_split": {h: summarize(halves[h]) for h in SPLITS},
        "by_split_type": {
            h: {
                t: summarize(half_types[(h, t)])
                for t in QUERY_TYPES
                if (h, t) in half_types
            }
            for h in SPLITS
        },
        "queries": per_query,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run the evaluation and print or write the JSON report."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", type=Path, help="Write JSON here, not stdout")
    args = parser.parse_args(argv)
    text = json.dumps(evaluate(), indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0
