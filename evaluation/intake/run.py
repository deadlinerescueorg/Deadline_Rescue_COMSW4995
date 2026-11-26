"""Replay the annotated bundles through the shipped intake HTTP endpoints."""

import json
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from intake.api import app

ROOT = Path(__file__).resolve().parent
BASE = "/api/intake"
ZONE = "America/New_York"
# Hand-annotated UTC start/end pairs for the Nov 22-Dec 6 local window.
FIRST = ("2026-11-24T15:00", "2026-11-24T16:00")
BUSY = {
    "weekly": [FIRST, ("2026-12-01T15:00", "2026-12-01T16:00")],
    "transparent": [],
    "all-day": [("2026-11-26T05:00", "2026-11-27T05:00")],
    "overlap": [("2026-11-24T15:00", "2026-11-24T17:30")],
    "floating": [("2026-11-28T14:30", "2026-11-28T16:00")],
    "exception": [FIRST],
}


def replay(case: dict, client: TestClient) -> dict:
    """Score raw predictions first, then replay human-reviewed gold records."""

    def call(path: str, **kwargs: object) -> list | dict:
        result = client.post(BASE + path, **kwargs)
        result.raise_for_status()
        return result.json()

    source = "Pasted instructions"
    if case["format"] == "pdf":
        source = f"bundle-{case['bundle']:02}.pdf"
        drafts = call(
            "/parse/pdf", files={"file": (source, (ROOT / source).read_bytes())}
        )
    else:
        drafts = call("/parse/text", json={"text": case["document"]})

    def deadlines(rows: list[dict]) -> Counter:
        return Counter((t["course"], t["title"], t["due"]) for t in rows if t["due"])

    gold = case["tasks"]
    predicted, expected = deadlines(drafts), deadlines(gold)
    hits = sum((predicted & expected).values())
    candidates = {(r["course"], r["title"]): r for r in drafts}
    reviewed = []

    for task in gold:
        draft = candidates.get((task["course"], task["title"]), {})
        reviewed.append(
            dict(
                task,
                id=draft.get("id", str(uuid4())),
                due=task["due"] or "2026-12-02T17:00",
                priority="normal",
                minutes=90,
                source=source,
                page=1,
            )
        )
    call("/confirm", json={"timezone": ZONE, "tasks": reviewed})
    calendar = case["calendar"]
    fname = calendar + ".ics"
    call(
        "/calendar",
        data={"start": "2026-11-22", "timezone": ZONE},
        files={"file": (fname, (ROOT / fname).read_bytes())},
    )
    # New client reads the persisted workspace using the same cookie.
    state = TestClient(app, cookies=client.cookies).get(BASE + "/workspace").json()
    rows = {t["id"]: t for t in state["tasks"]}

    def matches(task: dict) -> bool:
        local = datetime.fromisoformat(task["due"]).replace(tzinfo=ZoneInfo(ZONE))
        want = dict(
            task,
            due=local.astimezone(UTC).isoformat(),
            timezone=ZONE,
            estimated_minutes=90,
            completed_minutes=0,
        )
        return rows.get(task["id"]) == want

    spans = [(b["start"], b["end"]) for b in state["busy"]]
    flags = sum(
        any(
            r["course"] == g["course"]
            and r["title"] == g["title"]
            and r["needs_date_review"]
            and not r["due"]
            for r in drafts
        )
        for g in gold
        if not g["due"]
    )
    return {
        "bundle": case["bundle"],
        "split": case["split"],
        "tp": hits,
        "fp": sum(predicted.values()) - hits,
        "fn": sum(expected.values()) - hits,
        "missing": sum(not g["due"] for g in gold),
        "flagged": flags,
        "exact_tasks": len(rows) == len(reviewed) and all(map(matches, reviewed)),
        "exact_calendar": spans
        == [(a + ":00+00:00", b + ":00+00:00") for a, b in BUSY[calendar]]
        and all(b["source"] == fname for b in state["busy"]),
    }


def main() -> None:
    """Print a machine-readable scorecard for every bundle."""
    cases = json.loads((ROOT / "bundles.json").read_text())
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.dict("os.environ", DEADLINE_DB=str(Path(directory) / "eval.db")),
    ):
        results = [replay(c, TestClient(app)) for c in cases]
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
