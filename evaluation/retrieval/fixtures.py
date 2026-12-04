"""Seeded student workspaces for the retrieval evaluation.

Five invented students each hold 10 to 16 saved assignments across two to four
courses, plus a few saved decisions. The data lives in ``fixtures.json`` and is
hand-written to look like real course material: near-duplicate titles inside a
course ("Problem Set 3" and "Problem Set 4"), the same title in different
courses ("Midterm Exam") and excerpts that use different words from the title.

Records are keyed ``<workspace>.<short name>`` (``sam.os_proj``). The runner maps
a task key to a UUID with :func:`task_id`, and uses a decision key as the
decision's ``turn``, so gold labels can be written without knowing any id.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

FIXTURE_FILE = Path(__file__).with_name("fixtures.json")


@dataclass(frozen=True)
class Assignment:
    """One saved assignment as the student confirmed it."""

    key: str
    title: str
    course: str
    excerpt: str


@dataclass(frozen=True)
class SavedDecision:
    """One clarification or constraint saved to the agent's memory."""

    key: str
    kind: str
    text: str


@dataclass(frozen=True)
class Workspace:
    """A student's saved assignments and decisions."""

    name: str
    assignments: tuple[Assignment, ...]
    decisions: tuple[SavedDecision, ...]

    @property
    def owner(self) -> str:
        """The 43-character workspace token the intake API accepts."""
        return f"retrieval-eval-{self.name}".ljust(43, "x")


def task_id(key: str) -> UUID:
    """Return the deterministic UUID that stores the assignment ``key``."""
    return uuid5(NAMESPACE_URL, f"deadline-rescue-retrieval-eval/{key}")


def load_workspaces(path: Path = FIXTURE_FILE) -> tuple[Workspace, ...]:
    """Read the workspaces from ``path``, prefixing every key with its owner."""
    raw: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return tuple(
        Workspace(
            name=w["name"],
            assignments=tuple(
                Assignment(
                    f"{w['name']}.{a['key']}", a["title"], a["course"], a["excerpt"]
                )
                for a in w["assignments"]
            ),
            decisions=tuple(
                SavedDecision(f"{w['name']}.{d['key']}", d["kind"], d["text"])
                for d in w["decisions"]
            ),
        )
        for w in raw
    )


WORKSPACES: tuple[Workspace, ...] = load_workspaces()
