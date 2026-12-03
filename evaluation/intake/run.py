"""Replay the annotated bundles through the shipped intake HTTP endpoints.

Run from the repository root::

    python -m evaluation.intake.run --output results.json
    python -m evaluation.intake.run --split stress

Every bundle in ``bundles.json`` is parsed by the real ``/parse/text`` or
``/parse/pdf`` route, scored against hand-written gold labels **before** any
correction, then replayed as a reviewed confirmation plus a calendar import and
read back through ``/workspace`` with a fresh client.

Per-bundle counts (see :class:`BundleResult`):

* ``tp``/``fp``/``fn`` compare pre-filled ``(course, title, due)`` tuples.
  ``tp / (tp + fp)`` is the *dated-candidate precision* reported since the
  first evaluation; it ignores undated candidates.
* ``candidates``/``matched``/``spurious`` count every draft. A draft matches a
  gold assignment when its course and title are equal (each gold assignment
  can be matched once). ``matched / candidates`` is the *candidate precision*,
  which also penalizes spurious undated drafts such as office hours.
* ``missing``/``flagged`` count gold assignments that need review and how many
  of those were left blank with a review flag; ``false_flags`` counts matched
  drafts flagged for review although the gold label has an explicit deadline.
* ``round_trip_tasks``/``round_trip_calendar`` are persistence round-trip
  checks: the reviewed gold records and the calendar oracle must be read back
  unchanged. They do not measure extraction.
"""

import argparse
import json
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict, cast
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from intake.api import app

ROOT = Path(__file__).resolve().parent
BASE = "/api/intake"
ZONE = "America/New_York"
NO_COURSE = "Unspecified"
WINDOW_START = "2026-11-22"
# Hand-annotated UTC start/end pairs for the Nov 22-Dec 6 local window.
FIRST = ("2026-11-24T15:00", "2026-11-24T16:00")
BUSY: dict[str, list[tuple[str, str]]] = {
    "weekly": [FIRST, ("2026-12-01T15:00", "2026-12-01T16:00")],
    "transparent": [],
    "all-day": [("2026-11-26T05:00", "2026-11-27T05:00")],
    "overlap": [("2026-11-24T15:00", "2026-11-24T17:30")],
    "floating": [("2026-11-28T14:30", "2026-11-28T16:00")],
    "exception": [FIRST],
    # Stress-split fixtures (not shared with the development/held-out splits).
    # Weekly Pacific-time seminar 10:00-11:30 PST with one occurrence moved
    # by a RECURRENCE-ID override from Dec 1 to Dec 2 13:00-14:30 PST.
    "override": [
        ("2026-11-24T18:00", "2026-11-24T19:30"),
        ("2026-12-02T21:00", "2026-12-02T22:30"),
    ],
    # A floating daily 07:00-08:00 shift (COUNT=3) plus a cancelled event and a
    # DURATION-based Saturday event straddling the window end.
    "mixed": [
        ("2026-11-23T12:00", "2026-11-23T13:00"),
        ("2026-11-24T12:00", "2026-11-24T13:00"),
        ("2026-11-25T12:00", "2026-11-25T13:00"),
        ("2026-12-06T04:00", "2026-12-06T05:00"),
    ],
}


# Gold-label annotations that describe the source text but are not part of the
# saved assignment record (see GoldTask).
ANNOTATIONS = ("stated", "zone", "review_reason", "title_note")


class GoldTask(TypedDict):
    """A hand-labelled assignment; ``due`` is ``""`` when review is required."""

    title: str
    course: str
    due: str
    excerpt: str
    page: NotRequired[int]
    # Annotations for the ``real_dev`` and ``real_heldout`` splits. They record
    # what the text says independently of the due-date policy and are never
    # scored or confirmed.
    stated: NotRequired[str]
    zone: NotRequired[str]
    review_reason: NotRequired[str]
    title_note: NotRequired[str]


class Bundle(TypedDict):
    """One annotated document paired with a calendar fixture."""

    bundle: int
    split: str
    format: Literal["text", "pdf"]
    document: str
    tasks: list[GoldTask]
    calendar: str
    file: NotRequired[str]
    source: NotRequired[dict[str, str]]
    notes: NotRequired[str]


class BundleResult(TypedDict):
    """Scores for one bundle (see the module docstring for definitions)."""

    bundle: int
    split: str
    tp: int
    fp: int
    fn: int
    candidates: int
    matched: int
    spurious: int
    gold: int
    missing: int
    flagged: int
    false_flags: int
    pages_checked: int
    pages_correct: int
    round_trip_tasks: bool
    round_trip_calendar: bool


class Rate(TypedDict):
    """A ratio reported together with its numerator and denominator."""

    correct: int
    n: int
    percent: float | None


class SplitSummary(TypedDict):
    """Aggregated scores for one split."""

    bundles: int
    deadline_recall: Rate
    dated_candidate_precision: Rate
    candidate_precision: Rate
    assignment_recall: Rate
    review_flag_recall: Rate
    false_review_flags: int
    spurious_candidates: int
    page_attribution: Rate
    round_trip_tasks: Rate
    round_trip_calendar: Rate


class Report(TypedDict):
    """The machine-readable scorecard written by :func:`main`."""

    summary: dict[str, SplitSummary]
    bundles: list[BundleResult]


Key = tuple[str, str]


def load_bundles(path: Path = ROOT / "bundles.json") -> list[Bundle]:
    """Read the annotated manifest."""
    return cast("list[Bundle]", json.loads(path.read_text()))


def pdf_name(case: Bundle) -> str:
    """Return the PDF fixture file name for a PDF bundle."""
    return case.get("file", f"bundle-{case['bundle']:02}.pdf")


def _deadlines(rows: Iterable[dict[str, Any]]) -> Counter[tuple[str, str, str]]:
    """Count pre-filled ``(course, title, due)`` tuples."""
    return Counter((r["course"], r["title"], r["due"]) for r in rows if r["due"])


def _keys(rows: Iterable[dict[str, Any]]) -> Counter[Key]:
    """Count ``(course, title)`` keys."""
    return Counter((r["course"], r["title"]) for r in rows)


def pair(
    tasks: Sequence[GoldTask], drafts: Sequence[dict[str, Any]]
) -> list[dict[str, Any] | None]:
    """Match each gold task to at most one draft with the same key.

    Each draft is used once. Among same-key drafts, one with the task's
    deadline is preferred, then the earliest unused one.

    Returns:
        For each gold task, in order, its draft or ``None``.
    """
    unused: dict[Key, list[dict[str, Any]]] = {}
    for draft in drafts:
        unused.setdefault((draft["course"], draft["title"]), []).append(draft)
    paired: list[dict[str, Any] | None] = [None] * len(tasks)
    # Exact deadline matches first, so a later dated draft is not taken early.
    for exact in (True, False):
        for index, task in enumerate(tasks):
            pool = unused.get((task["course"], task["title"]), [])
            if paired[index] is not None or not pool:
                continue
            found = next((d for d in pool if d["due"] == task["due"]), None)
            if found is None and not exact:
                found = pool[0]
            if found is not None:
                pool.remove(found)
                paired[index] = found
    return paired


def score(
    case: Bundle, drafts: Sequence[dict[str, Any]]
) -> tuple[dict[str, int], list[dict[str, Any] | None]]:
    """Score raw drafts against the gold labels before any correction.

    Returns:
        The extraction counts and, for each gold task in order, its matching
        draft (see :func:`pair`) or ``None``.
    """
    gold = [dict(t) for t in case["tasks"]]
    predicted, expected = _deadlines(drafts), _deadlines(gold)
    hits = sum((predicted & expected).values())
    matched = sum((_keys(drafts) & _keys(gold)).values())
    paired = pair(case["tasks"], drafts)
    flagged = false_flags = pages_checked = pages_correct = 0
    for task, found in zip(case["tasks"], paired, strict=True):
        if found is None:
            continue
        review = bool(found["needs_date_review"]) and not found["due"]
        if task["due"]:
            false_flags += review
        else:
            flagged += review
        if case["format"] == "pdf":
            pages_checked += 1
            pages_correct += found["page"] == task.get("page", 1)
    counts = {
        "tp": hits,
        "fp": sum(predicted.values()) - hits,
        "fn": sum(expected.values()) - hits,
        "candidates": len(drafts),
        "matched": matched,
        "spurious": len(drafts) - matched,
        "gold": len(gold),
        "missing": sum(not t["due"] for t in case["tasks"]),
        "flagged": flagged,
        "false_flags": false_flags,
        "pages_checked": pages_checked,
        "pages_correct": pages_correct,
    }
    return counts, paired


def replay(case: Bundle, client: TestClient) -> BundleResult:
    """Score raw predictions first, then replay human-reviewed gold records."""

    def call(
        path: str,
        payload: object = None,
        files: dict[str, tuple[str, bytes]] | None = None,
        data: dict[str, str] | None = None,
    ) -> object:
        result = client.post(BASE + path, json=payload, files=files, data=data)
        result.raise_for_status()
        return cast("object", result.json())

    source = "Pasted instructions"
    if case["format"] == "pdf":
        source = pdf_name(case)
        drafts = call(
            "/parse/pdf", files={"file": (source, (ROOT / source).read_bytes())}
        )
    else:
        drafts = call("/parse/text", {"text": case["document"]})
    rows = cast("list[dict[str, Any]]", drafts)
    counts, candidates = score(case, rows)

    reviewed = [
        dict(
            {k: v for k, v in task.items() if k not in ANNOTATIONS},
            id=found["id"] if found else str(uuid4()),
            # The confirm route requires a course; the real splits have gold
            # tasks whose source names none (scored with course "").
            course=task["course"] or NO_COURSE,
            due=task["due"] or "2026-12-02T17:00",
            priority="normal",
            minutes=90,
            source=source,
            page=task.get("page", 1),
        )
        for task, found in zip(case["tasks"], candidates, strict=True)
    ]
    if reviewed:  # precision-check bundles have no gold tasks to confirm
        call("/confirm", {"timezone": ZONE, "tasks": reviewed})
    calendar = case["calendar"]
    fname = calendar + ".ics"
    call(
        "/calendar",
        data={"start": WINDOW_START, "timezone": ZONE},
        files={"file": (fname, (ROOT / fname).read_bytes())},
    )
    # New client reads the persisted workspace using the same cookie.
    state = cast(
        "dict[str, list[dict[str, Any]]]",
        TestClient(app, cookies=client.cookies).get(BASE + "/workspace").json(),
    )
    saved = {t["id"]: t for t in state["tasks"]}

    def persisted(task: dict[str, Any]) -> bool:
        local = datetime.fromisoformat(task["due"]).replace(tzinfo=ZoneInfo(ZONE))
        want = dict(
            task,
            due=local.astimezone(UTC).isoformat(),
            timezone=ZONE,
            estimated_minutes=90,
            completed_minutes=0,
        )
        return saved.get(task["id"]) == want

    spans = [(b["start"], b["end"]) for b in state["busy"]]
    oracle = [(a + ":00+00:00", b + ":00+00:00") for a, b in BUSY[calendar]]
    return {
        "bundle": case["bundle"],
        "split": case["split"],
        "tp": counts["tp"],
        "fp": counts["fp"],
        "fn": counts["fn"],
        "candidates": counts["candidates"],
        "matched": counts["matched"],
        "spurious": counts["spurious"],
        "gold": counts["gold"],
        "missing": counts["missing"],
        "flagged": counts["flagged"],
        "false_flags": counts["false_flags"],
        "pages_checked": counts["pages_checked"],
        "pages_correct": counts["pages_correct"],
        "round_trip_tasks": len(saved) == len(reviewed)
        and all(map(persisted, reviewed)),
        "round_trip_calendar": spans == oracle
        and all(b["source"] == fname for b in state["busy"]),
    }


def rate(correct: int, n: int) -> Rate:
    """Return ``correct / n`` as a percentage rounded to one decimal place."""
    return {
        "correct": correct,
        "n": n,
        "percent": round(100 * correct / n, 1) if n else None,
    }


def summarize(results: Sequence[BundleResult]) -> dict[str, SplitSummary]:
    """Aggregate per-bundle results by split, preserving first-seen order."""
    summary: dict[str, SplitSummary] = {}
    for split in dict.fromkeys(r["split"] for r in results):
        rows = [r for r in results if r["split"] == split]

        def total(field: str, rows: list[BundleResult] = rows) -> int:
            return sum(int(cast("dict[str, Any]", r)[field]) for r in rows)

        tp, fp, fn = total("tp"), total("fp"), total("fn")
        summary[split] = {
            "bundles": len(rows),
            "deadline_recall": rate(tp, tp + fn),
            "dated_candidate_precision": rate(tp, tp + fp),
            "candidate_precision": rate(total("matched"), total("candidates")),
            "assignment_recall": rate(total("matched"), total("gold")),
            "review_flag_recall": rate(total("flagged"), total("missing")),
            "false_review_flags": total("false_flags"),
            "spurious_candidates": total("spurious"),
            "page_attribution": rate(total("pages_correct"), total("pages_checked")),
            "round_trip_tasks": rate(total("round_trip_tasks"), len(rows)),
            "round_trip_calendar": rate(total("round_trip_calendar"), len(rows)),
        }
    return summary


def evaluate(cases: Sequence[Bundle]) -> Report:
    """Replay ``cases`` against a throwaway database and summarize them."""
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.dict("os.environ", DEADLINE_DB=str(Path(directory) / "eval.db")),
    ):
        results = [replay(c, TestClient(app)) for c in cases]
    return {"summary": summarize(results), "bundles": results}


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m evaluation.intake.run",
        description="Replay the annotated intake bundles through the HTTP API "
        "and print a JSON scorecard.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="write the JSON scorecard to this file instead of standard output",
    )
    parser.add_argument(
        "--split",
        action="append",
        help="only evaluate this split (repeatable), e.g. development, "
        "held-out or stress",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the evaluation and emit the scorecard; returns the exit status."""
    args = parse_args(argv)
    cases = load_bundles()
    if args.split:
        cases = [c for c in cases if c["split"] in args.split]
        if not cases:
            print(f"No bundles in split(s): {', '.join(args.split)}", file=sys.stderr)
            return 2
    text = json.dumps(evaluate(cases), indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
