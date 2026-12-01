# Conversation transcripts

The proposal lists transcripts among the final deliverables. This folder holds
transcripts of the chat agent working with a real model.

## Recorded transcripts

| Recorded (UTC) | Model | Commit | Transcript |
| --- | --- | --- | --- |
| 2026-12-01 20:37 | `nvidia/nemotron-3-ultra-550b-a55b:free` | `c66b211` | [`2026-12-01-nvidia-nemotron-3-ultra-550b-a55b-free.md`](2026-12-01-nvidia-nemotron-3-ultra-550b-a55b-free.md) |

**2026-12-01, the scripted scenario with a real model.** Every turn ended
without a blocker, in 9 model calls in total. The model drafted the plan,
turned the lost morning and the finished hour into proposals (and said nothing
changes until the student selects **Apply**), refused to export before
approval, and exported once the plan was approved. It never tried to approve
anything itself. Things a reader should know:

- **A stale claim in turn 4.** When refusing the export, the model said the
  lost-morning block and the logged hour were still pending proposals. Both had
  already been applied. The refusal itself was correct (no plan was approved).
- **A loose summary in turn 1.** It describes the two Problem Set 6 sessions
  on the first day as "09:00–10:00"; the plan had them at 09:00 and 10:30, as
  the turn 2 explanation shows.
- **Student-facing wording.** Replies quote internal version IDs and refer to
  a "calendar panel", which is not what the UI calls it.

Since this recording, the agent gives the model readable plan labels instead
of bare IDs, lists applied and dismissed proposals in each turn's memory (which
it says overrides earlier chat), and describes the app's real controls in the
system prompt. The prompt also asks for exact session times. See
[Reply wording](../../docs/p3-agent.md#reply-wording). The transcript has not
been re-recorded.

The [real-model evaluation runs](../real-model/README.md) and the
[smoke check](../smoke/README.md) cover the rest of the real-model work.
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
