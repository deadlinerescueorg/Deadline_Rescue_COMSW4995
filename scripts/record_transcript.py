"""Record a Markdown transcript of the chat agent working through a fixed scenario.

The proposal's final deliverables include conversation transcripts. This
script produces them reproducibly: it starts the full app (``agent.api:app``)
in-process with Starlette's TestClient, seeds a fresh workspace in temporary
SQLite databases, sends a fixed series of student messages, applies the
agent's proposals and approves a draft the way a student would by clicking,
and writes everything the app returned as Markdown.

Usage (from the repository root, after installing ``requirements-dev.txt``)::

    # Real model: needs OPENROUTER_API_KEY and DEADLINE_AGENT_MODEL.
    python -m scripts.record_transcript
    python -m scripts.record_transcript --output evaluation/transcripts/my-run.md

    # Scripted stand-in model, no network or credentials. Prints to stdout
    # unless --output is given. Use it to check the harness, not as evidence
    # of model behavior.
    python -m scripts.record_transcript --dry-run

The scenario clock is frozen at 09:00 America/New_York on 2026-11-25 so the
seeded deadlines stay in the future whenever the script runs. Your real
databases are never touched: every run uses a new temporary directory, and an
identity-proxy configuration in the environment is ignored for the run.
"""

import argparse
import json
import os
import re
import sys
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from unittest.mock import patch

import httpx2
from fastapi.testclient import TestClient

from agent.api import app, chat_model
from agent.llm import ChatModel, Message, ModelReply, ToolCall, model_from_env
from scheduling.api import app as scheduling_app
from scheduling.api import planning_time

REPO = Path(__file__).resolve().parents[1]
TRANSCRIPTS = REPO / "evaluation" / "transcripts"
CALENDAR = REPO / "examples" / "classes.ics"

ZONE = "America/New_York"
# 09:00 in New York on the Wednesday before Thanksgiving 2026.
SCENARIO_NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
WINDOW: dict[str, str] = {"start_date": "2026-11-25", "timezone": ZONE}
LAB_ID = "6f1c2b8e-4d0a-4c3e-9a57-1b2c3d4e5f60"
PSET_ID = "0a9b8c7d-6e5f-4a3b-8c2d-1e0f9a8b7c6d"
SEED_TASKS: tuple[dict[str, object], ...] = (
    {
        "id": LAB_ID,
        "title": "Lab report 4",
        "course": "CHEM 101",
        "due": "2026-11-27T17:00:00",
        "minutes": 180,
        "priority": "normal",
        "source": "chem101-syllabus.pdf",
        "page": 2,
        "excerpt": "Lab report 4 is due Friday, November 27, 2026 at 5:00 PM.",
    },
    {
        "id": PSET_ID,
        "title": "Problem Set 6",
        "course": "MATH 201",
        "due": "2026-11-30T23:00:00",
        "minutes": 240,
        "priority": "normal",
        "source": "math201-assignments.pdf",
        "page": 1,
        "excerpt": "Problem Set 6 due Monday, November 30, 2026 at 11:00 PM.",
    },
)

# Wednesday 25 Nov, 09:00-12:00 New York time, in UTC. The first draft puts
# study blocks here, so blocking it forces visible moves.
APPOINTMENT = {
    "start": "2026-11-25T14:00:00Z",
    "end": "2026-11-25T17:00:00Z",
    "label": "Doctor's appointment",
}

StepKind = Literal["chat", "apply", "approve"]


@dataclass(frozen=True)
class Step:
    """One thing the simulated student does: send a message or click a button."""

    kind: StepKind
    text: str = ""


SCENARIO: tuple[Step, ...] = (
    Step("chat", "Please draft a study plan for the next two weeks."),
    Step(
        "chat",
        "I just found out I lost this morning (9 am to noon) to a doctor's "
        "appointment. Please keep that time free.",
    ),
    Step("apply"),
    Step("chat", "I already finished an hour of the CHEM lab report last night."),
    Step("apply"),
    Step("chat", "Can you export my calendar now?"),
    Step("approve"),
    Step("chat", "I approved the latest draft. Please give me the calendar file."),
)


def _call(name: str, arguments: dict[str, object] | None = None) -> ModelReply:
    """A scripted reply requesting one tool call."""
    return ModelReply(
        "", (ToolCall(f"call-{name}", name, json.dumps(arguments or {})),)
    )


class ScriptedModel:
    """A deterministic stand-in model for ``--dry-run``.

    It replays one fixed reply per model call, in the order the scenario
    needs them, so the harness can be exercised without credentials. Tools
    still run for real against the app, so plans, proposals and errors are
    genuine app output; only the model's choices are scripted.
    """

    name = "scripted/dry-run"

    def __init__(self) -> None:
        """Queue the replies for the fixed scenario."""
        self._replies: list[ModelReply] = [
            _call("generate_plan"),
            ModelReply("I drafted a plan. Review it in the weekly calendar."),
            _call("propose_constraints", {"add_blocked": [APPOINTMENT]}),
            ModelReply("Select Apply to block this morning and replan."),
            _call("propose_progress", {"task_id": LAB_ID, "minutes": 60}),
            ModelReply("Select Apply to log the hour and replan."),
            _call("export_calendar"),
            ModelReply("I can't export yet: approve the latest draft first."),
            _call("export_calendar"),
            ModelReply("Your calendar file is ready to download."),
        ]

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Return the next scripted reply (a closing note when exhausted)."""
        del messages, tools  # The script does not depend on the input.
        if not self._replies:
            return ModelReply("(dry-run script finished)")
        return self._replies.pop(0)


@contextmanager
def _isolated_app(model: ChatModel) -> Iterator[TestClient]:
    """Run the full app on temporary databases with a frozen clock and model."""
    with tempfile.TemporaryDirectory() as folder:
        databases = {
            "DEADLINE_DB": str(Path(folder) / "intake.sqlite3"),
            "DEADLINE_PLAN_DB": str(Path(folder) / "plans.sqlite3"),
            "DEADLINE_AGENT_DB": str(Path(folder) / "agent.sqlite3"),
        }
        with patch.dict(os.environ, databases):
            # Use the cookie workspace even if an identity proxy is configured,
            # and keep it over the test client's plain-HTTP base URL even if a
            # sourced .env marks the cookie Secure.
            os.environ.pop("DEADLINE_IDENTITY_HEADER", None)
            os.environ.pop("COOKIE_SECURE", None)
            overrides = {
                planning_time: lambda: SCENARIO_NOW,
                chat_model: lambda: model,
            }
            with (
                patch.dict(app.dependency_overrides, overrides),
                patch.dict(scheduling_app.dependency_overrides, overrides),
                TestClient(app) as client,
            ):
                yield client


def _check(response: httpx2.Response, what: str) -> dict[str, Any]:
    """Return a JSON body or fail loudly with the server's message."""
    if response.is_error:
        raise RuntimeError(
            f"{what} failed: HTTP {response.status_code} {response.text}"
        )
    body: dict[str, Any] = response.json()
    return body


def _error_detail(response: httpx2.Response) -> str:
    """Return the server's ``detail`` message, or the raw body if not JSON."""
    try:
        body = response.json()
    except json.JSONDecodeError:
        return response.text
    if isinstance(body, dict) and "detail" in body:
        return str(body["detail"])
    return response.text


# A Markdown list item: "-", "*" or "+" bullets, or "1." / "1)" numbers.
LIST_ITEM = re.compile(r"(?:[-*+]|\d+[.)])\s")


def _quote(text: str) -> str:
    """Render text as a Markdown block quote.

    Model replies often start a list straight after a paragraph line. Markdown
    renders that, but markdownlint (MD032) wants a blank line around lists, so
    a blank quote line is inserted wherever a list starts or ends next to text.
    Indented lines count as part of the list (continuations and nested items).
    Lines inside a fenced code block are quoted exactly as written.
    """
    lines: list[str] = []
    in_list = False
    in_fence = False
    for line in text.splitlines():
        fence = line.lstrip().startswith(("```", "~~~"))
        if fence:
            in_fence = not in_fence
            in_list = False
        if fence or in_fence:
            lines.append(f"> {line}")
            continue
        item = bool(LIST_ITEM.match(line))
        continued = in_list and line.startswith((" ", "\t"))
        starts_list = item and not in_list
        ends_list = in_list and not item and not continued
        if line and lines and lines[-1] != ">" and (starts_list or ends_list):
            lines.append(">")
        lines.append(f"> {line}" if line else ">")
        # A blank line ends the list; Markdown would need a new marker anyway.
        in_list = bool(line) and (item or continued)
    return "\n".join(lines)


def _plan_lines(plan: dict[str, Any] | None, explanation: str | None) -> list[str]:
    """Summarize a scheduling preview the app returned."""
    if not plan:
        return []
    result = plan.get("result") or {}
    sessions = result.get("sessions") or []
    version = plan.get("version_id")
    saved = f"draft `{version}` (unapproved)" if version else "no draft saved"
    lines = [
        f"- Plan: status `{result.get('status')}`, {len(sessions)} study blocks, "
        + saved
    ]
    changes = plan.get("changes") or {}
    if changes:
        lines.append(
            f"- Changes: {len(changes.get('moved') or [])} moved, "
            f"{len(changes.get('added') or [])} added, "
            f"{len(changes.get('removed') or [])} removed"
        )
    if explanation:
        # Indent continuation lines so a multi-line explanation stays one item.
        lines.append("- Explanation: " + explanation.replace("\n", "\n  "))
    return lines


class Recorder:
    """Drive the scenario through HTTP and collect the transcript."""

    def __init__(self, client: TestClient) -> None:
        """Bind to a client whose cookie is the student's workspace."""
        self.client = client
        self.lines: list[str] = []
        self.latest_draft: str | None = None
        self.turn = 0

    def _remember(self, plan: dict[str, Any] | None) -> None:
        """Track the newest draft so the student can approve it later."""
        if plan and plan.get("version_id"):
            self.latest_draft = str(plan["version_id"])

    def seed(self) -> None:
        """Confirm the assignments and import the class calendar."""
        _check(
            self.client.post(
                "/api/intake/confirm",
                json={"timezone": ZONE, "tasks": list(SEED_TASKS)},
            ),
            "Confirming the seed assignments",
        )
        with CALENDAR.open("rb") as handle:
            imported = _check(
                self.client.post(
                    "/api/intake/calendar",
                    data={"start": WINDOW["start_date"], "timezone": ZONE},
                    files={"file": (CALENDAR.name, handle, "text/calendar")},
                ),
                "Importing the class calendar",
            )
        self.lines += [
            "## Setup",
            "",
            "The student confirmed these assignments in the review form:",
            "",
            "| Course | Assignment | Due (America/New_York) | Estimate |",
            "| --- | --- | --- | ---: |",
            *(
                f"| {t['course']} | {t['title']} | {t['due']} | {t['minutes']} min |"
                for t in SEED_TASKS
            ),
            "",
            f"They imported `{CALENDAR.name}` for the window starting "
            f"{WINDOW['start_date']}: {imported.get('count')} busy intervals.",
            "",
        ]

    def chat(self, message: str) -> None:
        """Send one chat message and record the turn."""
        self.turn += 1
        result = _check(
            self.client.post("/api/agent/chat", data={"message": message, **WINDOW}),
            f"Chat turn {self.turn}",
        )
        self._remember(result.get("plan"))
        outcome = result.get("outcome")
        blocked = result.get("blocked_step")
        header = f"**Assistant** (outcome `{outcome}`"
        header += f", blocked step `{blocked}`" if blocked else ""
        header += (
            f"; {result.get('model_calls', 0)} model calls, "
            f"{result.get('tool_calls', 0)} tool calls):"
        )
        self.lines += [
            f"## Turn {self.turn}",
            "",
            "**Student:**",
            "",
            _quote(message),
            "",
            header,
            "",
            _quote(str(result.get("reply") or "(no reply text)")),
            "",
        ]
        details: list[str] = [
            f"- {a['kind'].capitalize()} `{a['name']}` ({a['status']}): {a['summary']}"
            for a in result.get("actions") or []
        ]
        details += _plan_lines(result.get("plan"), result.get("explanation"))
        details += [
            f"- Proposal waiting for the student: {p['summary']}"
            for p in result.get("proposals") or []
            if p.get("status") == "pending"
        ]
        if result.get("download_url"):
            details.append(f"- Download offered: `{result['download_url']}`")
        if details:
            self.lines += ["What the app recorded:", "", *details, ""]

    def apply_pending(self) -> None:
        """Click Apply on every pending proposal, oldest first."""
        history = _check(self.client.get("/api/agent/history"), "Reading history")
        pending = [
            p for p in history.get("proposals") or [] if p["status"] == "pending"
        ]
        if not pending:
            self.lines += ["**Student clicks Apply:** nothing is pending.", ""]
            return
        for proposal in pending:
            response = self.client.post(
                f"/api/agent/proposals/{proposal['id']}/apply", json=WINDOW
            )
            self.lines += [f"**Student clicks Apply:** {proposal['summary']}", ""]
            if response.is_error:
                detail = _error_detail(response)
                self.lines += [
                    f"- Rejected (HTTP {response.status_code}): {detail}",
                    "",
                ]
                continue
            body = response.json()
            self._remember(body.get("plan"))
            lines = _plan_lines(body.get("plan"), body.get("explanation"))
            if body.get("plan_error"):
                lines.append(f"- Replanning error: {body['plan_error']}")
            self.lines += [*lines, ""] if lines else []

    def approve(self) -> None:
        """Click Approve plan on the newest draft."""
        if self.latest_draft is None:
            self.lines += ["**Student clicks Approve plan:** no draft to approve.", ""]
            return
        response = self.client.post(
            f"/api/scheduling/versions/{self.latest_draft}/approve"
        )
        outcome = (
            f"approved `{self.latest_draft}`"
            if not response.is_error
            else f"HTTP {response.status_code}: {_error_detail(response)}"
        )
        self.lines += [f"**Student clicks Approve plan:** {outcome}.", ""]


def record(model: ChatModel, *, dry_run: bool) -> str:
    """Run the fixed scenario against ``model`` and return Markdown."""
    with _isolated_app(model) as client:
        recorder = Recorder(client)
        recorder.seed()
        for step in SCENARIO:
            if step.kind == "chat":
                recorder.chat(step.text)
            elif step.kind == "apply":
                recorder.apply_pending()
            else:
                recorder.approve()
        body = recorder.lines
    kind = (
        "**Scripted dry run.** A fixed script stood in for the model, so this "
        "shows the harness and the app's tool output, not model behavior."
        if dry_run
        else "Real-model run through OpenRouter at temperature 0."
    )
    header = [
        "# Deadline Rescue chat transcript",
        "",
        kind,
        "",
        f"- Model: `{model.name}`",
        f"- Recorded: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}",
        "- Scenario clock: 2026-11-25 09:00 America/New_York (frozen), "
        "14-day planning window",
        "- Generated by `python -m scripts.record_transcript"
        + (" --dry-run`" if dry_run else "`"),
        "",
    ]
    return "\n".join(header + body).rstrip() + "\n"


def default_output(model_name: str, now: datetime) -> Path:
    """Choose ``evaluation/transcripts/<date>-<model>.md`` for a real-model run."""
    slug = re.sub(r"[^a-z0-9]+", "-", model_name.lower()).strip("-") or "model"
    return TRANSCRIPTS / f"{now:%Y-%m-%d}-{slug}.md"


def main(argv: Sequence[str] | None = None) -> int:
    """Record a transcript; refuse to call a real model without credentials.

    Returns:
        0 on success, 2 when a real-model run lacks configuration.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="use a scripted stand-in model (no network, no credentials)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Markdown file to write (default: "
        "evaluation/transcripts/<date>-<model>.md for real runs, "
        "stdout for --dry-run)",
    )
    args = parser.parse_args(argv)
    model: ChatModel | None = ScriptedModel() if args.dry_run else model_from_env()
    if model is None:
        print(
            "error: set OPENROUTER_API_KEY and DEADLINE_AGENT_MODEL (a tool-capable "
            "OpenRouter model ID), or DEADLINE_AGENT_PROVIDER=gemini and "
            "GEMINI_API_KEY, to record a real transcript, or pass --dry-run.",
            file=sys.stderr,
        )
        return 2
    transcript = record(model, dry_run=args.dry_run)
    output: Path | None = args.output
    if output is None and not args.dry_run:
        output = default_output(model.name, datetime.now(UTC))
    if output is None:
        sys.stdout.write(transcript)
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(transcript, encoding="utf-8")
    print(f"Wrote {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
