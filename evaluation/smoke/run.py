"""Real-model smoke check for the Deadline Rescue agent.

Two checks, both against live models (OpenRouter, or Gemini with
``--provider gemini``):

1. **Single tool call.** Each candidate model gets one system + user message
   and the full tool list. It passes if its only tool call is
   ``get_workspace`` (the system prompt asks for that first step).
2. **End-to-end turn.** The chosen model runs one real chat turn through
   ``agent.api:app`` on throwaway SQLite databases, seeded with one confirmed
   assignment. The record keeps the outcome, the tool calls, the validated
   draft and the full reply.

This is a smoke check, not an evaluation: one run, no repetitions, and the
server clock is live by default, so sessions depend on when it ran (tests pass
a fixed ``now``). The adversarial
evaluation (``python -m evaluation.agent``) is the systematic test.

Run from the repository root with the provider's key set (``OPENROUTER_API_KEY``
or ``GEMINI_API_KEY``, or any variable named by ``--api-key-env``), for example
from a git-ignored ``.env`` loaded with ``set -a; . ./.env; set +a``. The
README gives the full command; it passes the commit with ``--commit`` and
writes the record with ``--output evaluation/smoke/<date>-<provider>.json``.
The record names the provider and model, never the key or its variable.
"""

import argparse
import json
import logging
import os
import platform
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from datetime import time as dt_time
from importlib.metadata import version
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx2
from fastapi.testclient import TestClient

from agent.api import app, chat_model
from agent.llm import ChatCompletionsModel, ChatModel, ModelError
from agent.providers import (
    PROVIDERS,
    UnknownProviderError,
    add_provider_arguments,
    api_key_for,
    selected_provider,
)
from agent.tools import tool_schemas
from scheduling.api import app as scheduling_app
from scheduling.api import planning_time

LOG = logging.getLogger(__name__)

CANDIDATES = (
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "google/gemma-4-31b-it:free",
)
# The first model also runs the end-to-end turn. Gemini has one default.
GEMINI_CANDIDATES = (PROVIDERS["gemini"].default_model or "",)
ZONE = "America/New_York"
DAYS_TO_DEADLINE = 3
TASK = {
    "id": "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01",
    "title": "Lab report",
    "course": "CHEM 101",
    "minutes": 180,
    "priority": "normal",
    "source": "lab.pdf",
    "page": 1,
    "excerpt": "Submit the lab report.",
}
MESSAGE = "Please make me a study plan for this week."


def seed(now: datetime) -> tuple[dict[str, Any], dict[str, str]]:
    """Return the seeded task and planning window for a run at ``now``.

    The deadline follows the planning date (17:00 local, three days on), so a
    rerun on any day still has a future deadline to plan for.
    """
    today = now.astimezone(ZoneInfo(ZONE)).date()
    due = datetime.combine(today + timedelta(days=DAYS_TO_DEADLINE), dt_time(17))
    task = TASK | {"due": due.isoformat(timespec="seconds")}
    return task, {"start_date": today.isoformat(), "timezone": ZONE}


PROBE = (
    {
        "role": "system",
        "content": "You plan study time. Always call get_workspace before answering.",
    },
    {"role": "user", "content": "What is due this week?"},
)


def single_tool_call(model: ChatModel) -> dict[str, Any]:
    """Ask one model for its first step and check it calls ``get_workspace``.

    Failures are recorded rather than raised, so one bad probe does not throw
    away the requests the other checks already spent.
    """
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
    except Exception as error:
        # Record the failure and keep probing the other models, but print the
        # traceback: an unexpected error is a bug in the client or the script.
        LOG.exception("Single tool call to %s failed unexpectedly", model.name)
        return {
            "model": model.name,
            "ok": False,
            "error": "unexpected",
            "detail": f"{type(error).__name__}: {error}",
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


def end_to_end_turn(model: ChatModel, *, now: datetime | None = None) -> dict[str, Any]:
    """Run one real chat turn through the full app on throwaway databases.

    The database paths, the identity header and the app dependency overrides
    are all restored afterwards, even if the turn raises. ``now`` freezes the
    planning clock; by default the live server clock is used. An HTTP error or
    an unexpected exception is recorded with ``ok: False`` instead of raised.
    """
    overrides: dict[Callable[..., Any], Callable[..., Any]] = {
        chat_model: lambda: model
    }
    if now is not None:
        overrides[planning_time] = lambda: now
    with ExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(
            patch.dict(
                os.environ,
                {
                    "DEADLINE_DB": str(folder / "intake.sqlite3"),
                    "DEADLINE_PLAN_DB": str(folder / "plans.sqlite3"),
                    "DEADLINE_AGENT_DB": str(folder / "agent.sqlite3"),
                    # A sign-in proxy header from a sourced .env would make
                    # every request here answer 401 or 503.
                    "DEADLINE_IDENTITY_HEADER": "",
                    # The test client talks plain HTTP, so a Secure cookie
                    # would never come back and the chat turn would land in a
                    # new, empty workspace.
                    "COOKIE_SECURE": "",
                },
            )
        )
        for target in (app, scheduling_app):
            stack.enter_context(patch.dict(target.dependency_overrides, overrides))
        task, window = seed(now or datetime.now(UTC))
        try:
            return _turn(model, task, window)
        except httpx2.HTTPStatusError as error:
            return {
                "model": model.name,
                "ok": False,
                "status": error.response.status_code,
                "detail": error.response.text,
            }
        except Exception as error:
            # Keep the probe results already paid for, and show the traceback.
            LOG.exception("End-to-end turn with %s failed unexpectedly", model.name)
            return {
                "model": model.name,
                "ok": False,
                "status": None,
                "detail": f"{type(error).__name__}: {error}",
            }


def _turn(
    model: ChatModel, task: dict[str, Any], window: dict[str, str]
) -> dict[str, Any]:
    """Seed one assignment, send one message and summarize the result.

    The turn is ``ok`` only if it ended without a blocker and produced a
    feasible draft with sessions for the seeded assignment; a rate-limited
    model still gets HTTP 200 with a blocker, and an empty draft means the
    turn never saw the assignment.
    """
    with TestClient(app) as client:
        client.post(
            "/api/intake/confirm",
            json={"timezone": window["timezone"], "tasks": [task]},
        ).raise_for_status()
        start = time.monotonic()
        response = client.post("/api/agent/chat", data={"message": MESSAGE, **window})
        seconds = round(time.monotonic() - start, 1)
        response.raise_for_status()
        turn: dict[str, Any] = response.json()
    plan = turn.get("plan") or {}
    result = plan.get("result") or {}
    return {
        "model": model.name,
        "ok": turn["blocked_step"] is None
        and result.get("status") == "feasible"
        and bool(result.get("sessions")),
        "seconds": seconds,
        "seed_task": task,
        "window": window,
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


def run(
    models: Sequence[ChatModel],
    *,
    commit: str | None = None,
    now: datetime | None = None,
    provider: str = "openrouter",
) -> dict[str, Any]:
    """Probe every model, then run the end-to-end turn with the first one.

    ``now`` freezes the planning clock for the end-to-end turn (tests only).
    ``provider`` is the provider's name, recorded as is.
    """
    return {
        "run_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": commit,
        "provider": provider,
        "python": platform.python_version(),
        "ortools": version("ortools"),
        "chosen_model": models[0].name,
        "single_tool_call": [single_tool_call(model) for model in models],
        "end_to_end_turn": end_to_end_turn(models[0], now=now),
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run the smoke check against live models and write or print the record."""
    parser = argparse.ArgumentParser(description="Real-model smoke check.")
    parser.add_argument(
        "--models",
        nargs="+",
        help="Model IDs for the provider; the first one also runs the "
        "end-to-end turn (default: the provider's candidates).",
    )
    add_provider_arguments(parser)
    parser.add_argument("--output", type=Path, help="Write the JSON record here")
    parser.add_argument("--commit", help="Commit being tested, for the record")
    args = parser.parse_args(argv)
    try:
        provider = selected_provider(os.environ, args.provider)
    except UnknownProviderError as error:
        parser.error(str(error))
    key = api_key_for(provider, os.environ, args.api_key_env)
    if not key:
        # Never print or record a key, nor a name taken from the command line:
        # name the provider's own variable and point at the override.
        print(
            f"Set {provider.key_env} (or the variable named by --api-key-env) "
            "first (see the README).",
            file=sys.stderr,
        )
        return 2
    names = args.models or list(
        GEMINI_CANDIDATES if provider.name == "gemini" else CANDIDATES
    )
    models = [
        ChatCompletionsModel(api_key=key, model=name, provider=provider)
        for name in names
    ]
    record = run(models, commit=args.commit, provider=provider.name)
    data = json.dumps(record, indent=2) + "\n"
    if args.output:
        args.output.write_text(data, encoding="utf-8")
    else:
        print(data, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
