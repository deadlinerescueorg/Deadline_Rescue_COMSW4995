# Conversation transcripts

The proposal lists transcripts among the final deliverables. This folder holds
transcripts of the chat agent working with a real model.

**Status: pending.** No real-model transcript has been recorded yet. The team
has chosen `nvidia/nemotron-3-ultra-550b-a55b:free` (fallback
`google/gemma-4-31b-it:free`) and plans to record transcripts once the pending
agent changes are merged. The [smoke check](../smoke/README.md) confirmed
that the model works with this app. The agent's real-model adversarial run
and the scheduling single-shot LLM baseline are also still `not_run` (see the
[design document](../../docs/design.md#8-results)).
The upload transcript in [`intake/DESIGN.md`](../../intake/DESIGN.md#upload-transcript)
is a scripted trace of the intake routes and does not involve a model.

## Recording a transcript

### Scripted scenario (reproducible)

[`scripts/record_transcript.py`](../../scripts/record_transcript.py) runs the
full app (`agent.api:app`) in-process on temporary databases. The scenario
clock is frozen at 09:00 America/New_York on 2026-11-25. The script then:

1. confirms two assignments (CHEM 101 lab report, MATH 201 problem set) and
   imports `intake/examples/classes.ics`;
2. asks for a two-week study plan;
3. reports a lost morning, then clicks **Apply** on any proposal the agent
   made, which replans and records the moved sessions;
4. reports an hour of finished work and clicks **Apply** again;
5. asks for an export before approving, which the app must refuse;
6. clicks **Approve plan** on the newest draft;
7. asks for the calendar file again.

Every assistant reply, outcome, tool call, plan summary, explanation,
proposal and download link is written as Markdown.

```sh
# From the repository root, with requirements-dev.txt installed. Keep the key
# in the ignored .env file (see the README) and load it into this shell:
#   OPENROUTER_API_KEY=...
#   DEADLINE_AGENT_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free
set -a; . ./.env; set +a
python -m scripts.record_transcript   # writes evaluation/transcripts/<date>-<model>.md
```

One run makes roughly 10 to 20 model calls. OpenRouter's `:free` models have
per-minute and daily request limits. If a turn ends with a
`model:rate_limited` blocker, wait and rerun, or switch to the fallback model.

Without both variables the script refuses to run. `--output PATH` chooses
another file. Before committing a transcript, review it and redact anything
you do not want to publish.

`python -m scripts.record_transcript --dry-run` runs the same scenario with a
scripted stand-in model and prints the result. It needs no credentials and is
covered by `scripts/tests/test_record_transcript.py`. A dry run shows the
harness and the app's real tool output, but it says nothing about model
behavior. Do not commit one as a transcript.

### Interactive session (demo)

Start the app as described in the [README](../../README.md#run-the-app) with
`OPENROUTER_API_KEY` and `DEADLINE_AGENT_MODEL` set, then use the chat panel.
The chat, action log and pending proposals persist per workspace, and
`GET /api/agent/history` returns them as JSON. Save that response, or copy the
chat, into a Markdown file here and note the model ID and date.
