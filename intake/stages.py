"""Prerequisite links between confirmed tasks, and staged subtasks built on them.

A *link* says one task's work comes after another's: ``intake_links`` holds one
row per (owner, task, prerequisite). The scheduler receives the links as
``Task.prerequisite_ids`` and plans no block of a task before its
prerequisites' planned work ends (see ``scheduling.solver``).

A *stage* is an ordinary task whose ``parent`` column names the larger
assignment it was split from ("Pick topic", "Outline", "Draft" under "Research
paper"). Stage order is not stored separately: the stages of one parent form a
chain of links, each stage after the one before, and the parent's own
remaining work (its final step) comes after the last stage. :func:`chain`
rewrites that chain and :func:`stage_positions` reads the order back.

Every function here works on an open connection inside the caller's
``BEGIN IMMEDIATE`` transaction and leaves revision bumps to the caller, so a
whole request is one atomic write.
"""

import heapq
import sqlite3
from collections.abc import Collection, Iterable, Mapping, Sequence
from graphlib import CycleError, TopologicalSorter
from typing import NamedTuple

# Prerequisites one task may name directly, and stages one assignment may have.
MAX_PREREQUISITES = 20
MAX_STAGES = 12
CYCLE_MESSAGE = (
    "That order would loop back on itself: a step can't come after "
    "something that is waiting for it."
)
UNKNOWN_MESSAGE = "An earlier step isn't one of your saved assignments."

# task id -> the ids of the tasks it comes after.
Graph = dict[str, set[str]]


class LinkError(ValueError):
    """A requested set of links names an unknown task or makes a cycle."""


def load_graph(db: sqlite3.Connection, owner: str) -> Graph:
    """Return this owner's links as task id -> prerequisite ids."""
    graph: Graph = {}
    rows = db.execute(
        "SELECT task,prerequisite FROM intake_links WHERE owner=?", (owner,)
    )
    for task, prerequisite in rows:
        graph.setdefault(task, set()).add(prerequisite)
    return graph


def check_graph(graph: Mapping[str, Collection[str]], known: Collection[str]) -> None:
    """Require every link to join two known, distinct tasks without a cycle.

    Raises:
        LinkError: For an unknown task or self link (:data:`UNKNOWN_MESSAGE`
            or :data:`CYCLE_MESSAGE`) or a cycle (:data:`CYCLE_MESSAGE`).
    """
    for task, prerequisites in graph.items():
        if task not in known or any(p not in known for p in prerequisites):
            raise LinkError(UNKNOWN_MESSAGE)
        if task in prerequisites:
            raise LinkError(CYCLE_MESSAGE)
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise LinkError(CYCLE_MESSAGE) from exc


def save_graph(
    db: sqlite3.Connection,
    owner: str,
    before: Mapping[str, Collection[str]],
    after: Graph,
) -> set[str]:
    """Write the difference between two link graphs; return the tasks changed.

    Only tasks whose prerequisite set changed are touched. The caller bumps
    their revisions (or not) as its endpoint documents.
    """
    changed = {
        task
        for task in set(before) | set(after)
        if set(before.get(task, ())) != after.get(task, set())
    }
    for task in sorted(changed):
        db.execute("DELETE FROM intake_links WHERE owner=? AND task=?", (owner, task))
        db.executemany(
            "INSERT INTO intake_links(owner,task,prerequisite) VALUES (?,?,?)",
            [(owner, task, p) for p in sorted(after.get(task, ()))],
        )
    return changed


def without(graph: Mapping[str, Collection[str]], removed: Iterable[str]) -> Graph:
    """Return the links left after deleting ``removed`` tasks, re-stitched.

    A dependent of a removed task inherits that task's own prerequisites, so
    deleting "Outline" from "Topic -> Outline -> Draft" leaves "Topic ->
    Draft": the order of everything that remains is unchanged.
    """
    result = {task: set(prerequisites) for task, prerequisites in graph.items()}
    for gone in removed:
        inherited = result.pop(gone, set())
        for prerequisites in result.values():
            if gone in prerequisites:
                prerequisites.discard(gone)
                prerequisites.update(inherited)
    return {
        task: prerequisites for task, prerequisites in result.items() if prerequisites
    }


def chain(
    graph: Mapping[str, Collection[str]], parent: str, order: Sequence[str]
) -> Graph:
    """Return ``graph`` with one parent's stages chained in ``order``.

    Links among the parent and its stages are replaced: each stage comes after
    the one before and the parent after the last stage. Links to or from
    tasks outside the group are kept.
    """
    group = {parent, *order}
    result = {
        task: set(prerequisites) - group if task in group else set(prerequisites)
        for task, prerequisites in graph.items()
    }
    for earlier, later in zip((*order[:-1],), order[1:], strict=True):
        result.setdefault(later, set()).add(earlier)
    if order:
        result.setdefault(parent, set()).add(order[-1])
    return {
        task: prerequisites for task, prerequisites in result.items() if prerequisites
    }


class StageRow(NamedTuple):
    """The fields :func:`stage_positions` orders stages by."""

    id: str
    parent: str
    due: str
    title: str


def stage_positions(
    stages: Iterable[StageRow], graph: Mapping[str, Collection[str]]
) -> dict[str, int]:
    """Number each parent's stages 1, 2, ... in their linked order.

    The links decide the order, including links through tasks outside the
    group (a stage after a task that comes after another stage); stages the
    links leave unordered (only possible after direct ``PATCH`` edits) fall
    back to due date, then title, then id, so the numbering is deterministic.
    """
    groups: dict[str, list[StageRow]] = {}
    for stage in stages:
        groups.setdefault(stage.parent, []).append(stage)
    positions: dict[str, int] = {}
    for members in groups.values():
        rank = {s.id: (s.due, s.title, s.id) for s in members}
        waiting = {s.id: ancestors(graph, s.id) & set(rank) for s in members}
        # Kahn's algorithm, always taking the best-ranked stage that is ready.
        # Links are acyclic (checked on every write), so every stage is taken.
        ready = [rank[task] for task, before in waiting.items() if not before]
        heapq.heapify(ready)
        number = 0
        while ready:
            task = heapq.heappop(ready)[2]
            number += 1
            positions[task] = number
            for later, before in waiting.items():
                if task in before:
                    before.discard(task)
                    if not before:
                        heapq.heappush(ready, rank[later])
    return positions


def ancestors(graph: Mapping[str, Collection[str]], task: str) -> set[str]:
    """Return every task that ``task`` comes after, directly or not."""
    found: set[str] = set()
    stack = list(graph.get(task, ()))
    while stack:
        earlier = stack.pop()
        if earlier not in found:
            found.add(earlier)
            stack.extend(graph.get(earlier, ()))
    return found
