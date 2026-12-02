# Deadline Rescue

[![CI](https://github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/actions/workflows/ci.yml)
[![CodeQL](https://github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/actions/workflows/codeql.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995/badge)](https://scorecard.dev/viewer/?uri=github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995)
![Python 3.11 | 3.12 | 3.13 | 3.14](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue)

Deadline Rescue is an LLM agent that helps students recover from disrupted
academic schedules. Students import assignments from course PDFs or pasted
instructions and fixed commitments from `.ics` calendars. They confirm each
deadline and effort estimate, then get a validated two-week study plan from a
constraint solver. When something changes ("I lost Thursday evening", "I
finished an hour of the lab"), they tell the chat assistant. It proposes the
change, the student applies it, and the plan is revised with each moved
session explained. The model chooses tools; code enforces scheduling
correctness, approval and export. This is the final project for COMS 4995-15,
Introduction to Designing LLM Agents (Fall 2026).

- [Design document](docs/design.md): architecture, decision flow, guardrails,
  proposal mapping, results and limitations
- [Final project proposal](docs/proposal.md) ([PDF](docs/proposal.pdf))

![The plan view: a one-line summary ("You're on track."), the next session, and the week on a time grid next to the planning assistant](docs/screenshots/desktop-3-on-track.jpg)

More screenshots are under [Screenshots](#screenshots).

## Team

| Member | Role | Owns | Handoff |
| --- | --- | --- | --- |
| Trisha Raji Srikanth ([@TrishaSrikanth-459](https://github.com/TrishaSrikanth-459)) | Person 1: intake and memory | Document and calendar parsing, review and confirmation, SQLite memory, search, intake evaluation | [docs/intake.md](docs/intake.md) |
| Yicheng Liu ([@TIMETSS](https://github.com/TIMETSS)) | Person 2: scheduling | CP-SAT solver, independent validator, replanning, plan versions, approval and `.ics` export, planning evaluation | [docs/scheduling.md](docs/scheduling.md) |
| Kaitlyn Bassford ([@dpologdvinity](https://github.com/dpologdvinity)) | Person 3: agent and UI | Chat agent, tools, guardrails, identity, integrated React UI, adversarial evaluation | [docs/agent.md](docs/agent.md) |

## Quickstart

Requirements: Python 3.11 or newer (CI tests 3.11 to 3.14) and Node 24
(`ui/.nvmrc`). An OpenRouter key is only needed for the chat assistant.

```sh
git clone https://github.com/deadlinerescueorg/Deadline_Rescue_COMSW4995.git
cd Deadline_Rescue_COMSW4995
uv venv && source .venv/bin/activate      # or: python -m venv .venv && source .venv/bin/activate
uv pip install -r requirements.lock       # exact, hash-checked versions used by CI
                                          # (or: python -m pip install -r requirements.lock)
npm ci --prefix ui
npm run build --prefix ui
```

`requirements.lock` pins every Python package that CI uses. The ranged files
(`intake/`, `scheduling/` and `agent/requirements.txt`, plus
`requirements-dev.txt`) stay the source of truth, and Dependabot updates them.
To install only the runtime packages within their ranges, run
`python -m pip install -r intake/requirements.txt -r scheduling/requirements.txt -r agent/requirements.txt`.

## Run the app

<a id="scheduling-preview"></a>

From the repository root, after the quickstart:

```sh
cp .env.example .env                      # then add your key; .env is git-ignored
set -a; . ./.env; set +a                  # nothing loads .env automatically
python -m uvicorn agent.api:app --reload
```

Open [the local workspace](http://127.0.0.1:8000). The page opens on one
sentence about where you stand and follows three steps:

1. **Add work.** Paste assignment instructions or drop a course PDF, then
   select **Find assignments**. Optionally drop an `.ics` calendar so study
   time avoids your classes and shifts.
2. **Check details.** Only the fields that need you are highlighted (a
   deadline the text did not state clearly, a missing time estimate). Fix
   them and select **Save assignments**.
3. **Your plan.** Select **Make my plan** to see the week on a time grid,
   then **Approve this plan** and **Download calendar (.ics)**.

Time zone, the first day of the two-week window, study limits, imported
calendars, plan history and deleting your data are under **Settings**.

Without `OPENROUTER_API_KEY` and `DEADLINE_AGENT_MODEL`, everything except the
chat works, and chat turns report that the assistant is not configured.
`scheduling.api:app` serves the same app without the chat agent, and
`intake.api:app` serves intake alone.

Calendar imports cover the date range selected at import. Reimport your
calendars when the planning window or time zone changes.

### Progress and replanning

Log completed minutes on the remaining-work checklist, or tell the assistant.
After updating progress, assignments or busy times, select **Replan, keeping
what I can**.
The new draft keeps usable blocks from the previous plan and highlights the
moves. Each successful draft or replan appears in Plan history, including after
a page reload. A work update makes the prior approval stale, so replan and
approve the new version before downloading.

### Chat assistant

The assistant turns plain-language updates into tool calls against the same
workspace. Changes to confirmed records are proposals that you apply, and the
assistant cannot approve a plan or export without your approval. See the
[agent handoff](docs/agent.md) for the decision flow, tools, guardrails and
routes.

### Environment variables

| Variable | Used by | Default | Meaning |
| --- | --- | --- | --- |
| `DEADLINE_DB` | intake | `deadline.sqlite3` | SQLite file for confirmed tasks, busy times and logged work |
| `DEADLINE_PLAN_DB` | scheduling | `deadline-plans.sqlite3` | SQLite file for plan versions, approvals and declared constraints |
| `DEADLINE_AGENT_DB` | agent | `deadline-agent.sqlite3` | SQLite file for chat, action log, decisions and proposals |
| `COOKIE_SECURE` | intake | unset | Set to `1` to mark the workspace cookie `Secure` (required behind HTTPS) |
| `OPENROUTER_API_KEY` | agent, evaluations | unset | OpenRouter credential. Keep it in `.env` only. Without it, chat reports a `model:not_configured` blocker. |
| `DEADLINE_AGENT_MODEL` | agent, evaluations | unset | Tool-capable OpenRouter model ID. The team uses `nvidia/nemotron-3-ultra-550b-a55b:free`; the fallback is `google/gemma-4-31b-it:free`. |
| `DEADLINE_AGENT_DAILY_TURNS` | agent | unset | Server-wide cap on chat turns per day across all workspaces, on top of the per-workspace limits (6 a minute, 100 a day). Set it when many students share one provider key. Unset, malformed or non-positive values mean no shared cap. |
| `DEADLINE_AGENT_TIMEOUT` | agent | `30` | Seconds per model call. Values outside 0 to 120, or not numbers, fall back to 30. |
| `DEADLINE_IDENTITY_HEADER` | agent | unset | Trusted header set by an authenticating reverse proxy, for example `X-Forwarded-User`. When set, cookies are ignored, and standalone `intake.api:app` and `scheduling.api:app` answer 503. |
| `DEADLINE_IDENTITY_SECRET` | agent | unset | HMAC key of at least 32 characters, used with the identity header. It is a permanent pseudonymization key: back it up and do not rotate it without migrating data. |

Database paths are relative to the working directory. Put `OPENROUTER_API_KEY`
and `DEADLINE_AGENT_MODEL` in a `.env` file, which is git-ignored, and load it
into your shell with `set -a; . ./.env; set +a`. The app does not read `.env`
on its own. [`.env.example`](.env.example) lists the variables with no values.
Read the [identity section](docs/agent.md#identity-and-workspaces) before
enabling the identity proxy.

OpenRouter's `:free` models have per-minute and daily request limits. When a
limit is hit, the turn ends with a `model:rate_limited` blocker. Approvals
never change, but work the turn already did stays (a draft, a pending proposal
or an imported calendar attachment), and the reply lists it. Review it before
retrying, wait, or switch to the fallback model.

## Results

Every evaluation runs offline with no model credentials. The committed JSON is
authoritative. CI reruns each evaluation on every pull request and fails if
the committed results no longer match (latency fields ignored). The
[design document](docs/design.md#8-results) summarizes the results, with
caveats.

| Evaluation | What it covers | Write-up | Committed results |
| --- | --- | --- | --- |
| Intake extraction | 34 annotated document and calendar bundles (12 development, 12 held out, 10 stress): deadline precision and recall, clarification flags, exact saved records | [evaluation/intake/README.md](evaluation/intake/README.md) | [results.json](evaluation/intake/results.json) |
| Scheduling | 72 two-turn planning scenarios (20 development, 40 held-out variants, 12 open-horizon stress): valid plans, feasibility status, preserved work, moved blocks, latency | [docs/scheduling.md](docs/scheduling.md#evaluation) | [evaluation/scheduling/results.json](evaluation/scheduling/results.json) |
| Agent adversarial | 29 scenarios: injection, isolation, malformed files, conflicting dates, timeouts, export and multi-turn tasks, against a compromised scripted model | [docs/agent.md](docs/agent.md#adversarial-failure-and-task-evaluation) | [evaluation/agent/results.json](evaluation/agent/results.json) |

Real-model runs (OpenRouter free tier, `nvidia/nemotron-3-ultra-550b-a55b:free`,
2026-12-01) are recorded separately because they are not deterministic: a
[conversation transcript](evaluation/transcripts/README.md), a
[smoke check](evaluation/smoke/README.md) and a
[partial real-model agent run](evaluation/agent/real-model/README.md) (9 of 20
scenarios before the daily request cap; the seven safety invariants held in all
9). The single-shot LLM planning baseline is still `not_run`.

## Reproduce the evaluations

From the repository root, with the quickstart environment active:

```sh
# Intake: 34 bundles through the real HTTP routes (prints JSON)
python -m evaluation.intake.run > /tmp/intake-results.json
python -m scripts.compare_results evaluation/intake/results.json /tmp/intake-results.json

# Scheduling: 72 scenarios with the CP-SAT planner
python -m evaluation.scheduling --output /tmp/scheduling.json
python -m scripts.compare_results evaluation/scheduling/results.json /tmp/scheduling.json

# Agent: adversarial scenarios against a compromised scripted model
python -m evaluation.agent --output /tmp/agent.json
python -m scripts.compare_results evaluation/agent/results.json /tmp/agent.json
```

`scripts/compare_results.py` ignores latency fields and the Python/OR-Tools
version block. Any other difference is real drift.

The model-backed runs need `OPENROUTER_API_KEY` and use OpenRouter credits or
free-tier quota:

```sh
set -a; . ./.env; set +a
python -m evaluation.agent --model --output report.json                # real-model adversarial run
python -m evaluation.scheduling --baseline-model "$DEADLINE_AGENT_MODEL" \
  --output /tmp/scheduling-baseline.json                                  # single-shot LLM baseline
python -m scripts.record_transcript                                    # transcript in evaluation/transcripts/
```

## Documentation

| Document | Contents |
| --- | --- |
| [docs/design.md](docs/design.md) | System design document (start here) |
| [docs/proposal.md](docs/proposal.md) | Final project proposal ([PDF](docs/proposal.pdf)) |
| [ui/README.md](ui/README.md) | Web interface: development server, layout, checks |
| [intake/README.md](intake/README.md) | Intake setup, sample walkthrough and API |
| [docs/intake.md](docs/intake.md) | Intake and memory design, upload transcript |
| [evaluation/intake/README.md](evaluation/intake/README.md) | Intake evaluation protocol and results |
| [docs/scheduling.md](docs/scheduling.md) | Scheduling handoff: solver, API, replanning walkthrough, evaluation |
| [docs/agent.md](docs/agent.md) | Agent handoff: decision flow, tools, guardrails, identity, adversarial evaluation |
| [evaluation/transcripts/README.md](evaluation/transcripts/README.md) | How conversation transcripts are recorded |

## Repository map

```text
agent/               chat agent: turn loop, tools, guardrails, memory, identity, OpenRouter client
  api.py             agent.api:app, the full application
scheduling/          CP-SAT solver, validator, replanning, plan store, .ics export
  api.py             scheduling.api:app (mounts intake)
intake/              PDF/text and .ics parsing, confirmation, SQLite memory, search
  api.py             intake.api:app (serves the built UI)
ui/                  React 19 + Vite front end (chat, review form, weekly calendar)
examples/            sample assignment PDF/text and class calendar
evaluation/intake/   34 annotated bundles, runner and committed results
evaluation/scheduling/  72-scenario planning evaluation: runner, cases, oracle, results
evaluation/agent/    adversarial evaluation: runner, results, real-model runs
evaluation/smoke/    live-model smoke check
evaluation/transcripts/  live-model conversation transcripts and how to record them
scripts/             compare_results.py (evaluation drift check), record_transcript.py
docs/                design document, proposal, handoffs
requirements.lock    exact Python versions used by CI (generated)
requirements-dev.txt development tools plus the three runtime requirement files
```

## Screenshots

| | |
| --- | --- |
| ![Empty workspace: "Let's get you a plan." with one form to paste or drop assignments](docs/screenshots/desktop-1-empty.jpg) | ![Check details: only the unclear deadline and missing estimate are highlighted](docs/screenshots/desktop-2-check-details.jpg) |
| ![The week on a time grid, with busy times hatched and deadlines marked](docs/screenshots/desktop-4-week.jpg) | ![A plan that does not fit, with one-click ways to make it fit](docs/screenshots/desktop-5-tight.jpg) |

| | | |
| --- | --- | --- |
| ![Phone: the summary and the plan](docs/screenshots/mobile-1-plan.jpg) | ![Phone: one day at a time](docs/screenshots/mobile-2-agenda.jpg) | ![Phone: the assistant tab](docs/screenshots/mobile-3-assistant.jpg) |

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for local checks, the linters, regenerating `requirements.lock`,
Dependabot and the merge rules.
