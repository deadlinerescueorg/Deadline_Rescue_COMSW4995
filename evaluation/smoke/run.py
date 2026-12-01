"""Real-model smoke check for the Deadline Rescue agent.

Two checks, both against live OpenRouter models:

1. **Single tool call.** Each candidate model gets one system + user message
   and the full tool list. It passes if its only tool call is
   ``get_workspace`` (the system prompt asks for that first step).
2. **End-to-end turn.** The chosen model runs one real chat turn through
   ``agent.api:app`` on throwaway SQLite databases, seeded with one confirmed
   assignment. The record keeps the outcome, the tool calls, the validated
   draft and the full reply.

This is a smoke check, not an evaluation: one run, no repetitions, and the
server clock is live, so sessions depend on when it ran. The adversarial
evaluation (``python -m agent.evaluation``) is the systematic test.

Run from the repository root with ``OPENROUTER_API_KEY`` set (for example from
a git-ignored ``.env`` loaded with ``set -a; . ./.env; set +a``). The README
gives the full command; it passes the commit with ``--commit`` and writes the
record with ``--output evaluation/smoke/<date>-openrouter.json``.
"""

import argparse
import json
import os
import platform
import sys
import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from agent.api import app, chat_model
from agent.llm import ChatModel, ModelError, OpenRouterModel
from agent.tools import tool_schemas

CANDIDATES = (
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "google/gemma-4-31b-it:free",
)
TASK = {
    "id": "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01",
    "title": "Lab report",
    "course": "CHEM 101",
    "due": "2026-12-04T17:00:00",
    "minutes": 180,
    "priority": "normal",
    "source": "lab.pdf",
    "page": 1,
    "excerpt": "Submit the lab report.",
}
MESSAGE = "Please make me a study plan for this week."
WINDOW = {"start_date": "2026-12-01", "timezone": "America/New_York"}
PROBE = (
    {
        "role": "system",
        "content": "You plan study time. Always call get_workspace before answering.",
    },
    {"role": "user", "content": "What is due this week?"},
)


def single_tool_call(model: ChatModel) -> dict[str, Any]:
    """Ask one model for its first step and check it calls ``get_workspace``."""
    start = time.monotonic()
    try:
        reply = model.complete(list(PROBE), tool_schemas())
    except ModelError as error:
        return {
            "model": model.name,
            "ok": False,
            "error": error.kind.value,
            "detail": error.detail,
            "seconds": round(time.monotonic() - start, 1),
        }
    calls = [[call.name, call.arguments] for call in reply.tool_calls]
    return {
        "model": model.name,
        "ok": [name for name, _ in calls] == ["get_workspace"],
        "seconds": round(time.monotonic() - start, 1),
        "tool_calls": calls,
        "usage": None if reply.usage is None else vars(reply.usage),
    }


def end_to_end_turn(model: ChatModel) -> dict[str, Any]:
    """Run one real chat turn through the full app on throwaway databases."""
    with tempfile.TemporaryDirectory() as folder:
        stores = {
            "DEADLINE_DB": str(Path(folder) / "intake.sqlite3"),
            "DEADLINE_PLAN_DB": str(Path(folder) / "plans.sqlite3"),
            "DEADLINE_AGENT_DB": str(Path(folder) / "agent.sqlite3"),
        }
        previous = {key: os.environ.get(key) for key in stores}
        os.environ.update(stores)
        try:
            return _turn(model)
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def _turn(model: ChatModel) -> dict[str, Any]:
    """Seed one assignment, send one message and summarize the result."""
    app.dependency_overrides[chat_model] = lambda: model
    try:
        with TestClient(app) as client:
            client.post(
                "/api/intake/confirm",
                json={"timezone": WINDOW["timezone"], "tasks": [TASK]},
            ).raise_for_status()
            start = time.monotonic()
            response = client.post(
                "/api/agent/chat", data={"message": MESSAGE, **WINDOW}
            )
            seconds = round(time.monotonic() - start, 1)
            response.raise_for_status()
            turn: dict[str, Any] = response.json()
    finally:
        app.dependency_overrides.pop(chat_model, None)
    plan = turn.get("plan") or {}
    result = plan.get("result") or {}
    return {
        "model": model.name,
        "seconds": seconds,
        "seed_task": TASK,
        "window": WINDOW,
        "message": MESSAGE,
        "outcome": turn["outcome"],
        "blocked_step": turn["blocked_step"],
        "model_calls": turn["model_calls"],
        "tool_calls": turn["tool_calls"],
        "actions": [
            {key: action[key] for key in ("kind", "name", "status", "summary")}
            for action in turn["actions"]
        ],
        "plan_status": result.get("status"),
        "sessions": result.get("sessions", []),
        "reply": turn["reply"],
    }


def run(models: Sequence[ChatModel], *, commit: str | None = None) -> dict[str, Any]:
    """Probe every model, then run the end-to-end turn with the first one."""
    return {
        "run_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": commit,
        "python": platform.python_version(),
        "ortools": version("ortools"),
        "chosen_model": models[0].name,
        "single_tool_call": [single_tool_call(model) for model in models],
        "end_to_end_turn": end_to_end_turn(models[0]),
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run the smoke check against live models and write or print the record."""
    parser = argparse.ArgumentParser(description="Real-model smoke check.")
    parser.add_argument(
        "--models",
        nargs="+",
        default=list(CANDIDATES),
        help="OpenRouter model IDs; the first one also runs the end-to-end turn.",
    )
    parser.add_argument("--output", type=Path, help="Write the JSON record here")
    parser.add_argument("--commit", help="Commit being tested, for the record")
    args = parser.parse_args(argv)
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        print("Set OPENROUTER_API_KEY first (see the README).", file=sys.stderr)
        return 2
    models = [OpenRouterModel(api_key=key, model=name) for name in args.models]
    data = json.dumps(run(models, commit=args.commit), indent=2) + "\n"
    if args.output:
        args.output.write_text(data, encoding="utf-8")
    else:
        print(data, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
