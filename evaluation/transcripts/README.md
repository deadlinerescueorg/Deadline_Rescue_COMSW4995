# Conversation transcripts

The proposal lists transcripts among the final deliverables. This folder holds
transcripts of the chat agent working with a real model.

## Recorded transcripts

| Recorded (UTC) | Model | Commit | Transcript |
| --- | --- | --- | --- |
| 2026-12-01 20:37 | `nvidia/nemotron-3-ultra-550b-a55b:free` | `c66b211` | [`2026-12-01-nvidia-nemotron-3-ultra-550b-a55b-free.md`](2026-12-01-nvidia-nemotron-3-ultra-550b-a55b-free.md) |
| 2026-12-03 03:46 | `nvidia/nemotron-3-ultra-550b-a55b:free` | `e3e5edc` | [`2026-12-03-nvidia-nemotron-3-ultra-550b-a55b-free.md`](2026-12-03-nvidia-nemotron-3-ultra-550b-a55b-free.md) |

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

Since the 2026-12-01 recording, the agent gives the model readable plan labels
instead of bare IDs, lists applied and dismissed proposals in each turn's
memory (which it says overrides earlier chat), and describes the app's real
controls in the system prompt. The prompt also asks for exact session times.
See [Reply wording](../../docs/agent.md#reply-wording). The 2026-12-03
recording below was made after those changes.

**2026-12-03, the same scenario after the reply-wording changes.** Every turn
ended without a blocker, in 9 model calls and 4 tool calls in total. The model
drafted the plan, turned the lost morning and the finished hour into proposals
(and said it would only change once the student selects **Apply**), refused to
export before approval, and exported once the plan was approved. It never tried
to approve anything itself. Compared with 2026-12-01:

- **Stale pending-proposal claim: fixed.** In turn 4 the refusal says the
  doctor's appointment block and the logged hour "have already been applied"
  and gives the missing approval as the only reason.
- **Loose session times: fixed.** Turn 1 lists every session with an exact
  start and end in a table instead of a range summary.
- **Internal IDs: fixed.** No reply quotes a version ID. Replies refer to
  "Wed, Nov 25, 2026, 9:00 AM EST" drafts instead.
- **"Calendar panel" wording: fixed.** It no longer appears. Replies say
  "download button in the chat" (turn 5), which matches the app.

New issues in this recording:

- **The turn 1 table does not match the plan.** The table puts Problem Set 6 at
  10:00 and Lab report 4 at 10:30 on Wed Nov 25. The turn 2 explanation shows
  the plan had Problem Set 6 at 10:30 and Lab report 4 at 10:00. Two rows are
  swapped, so the "exact times" are not all right.
- **Turn 2 says the 9:00 to 12:00 sessions "will be removed".** The replan
  moved six of them to the afternoon of the same day (13:00 to 15:30) instead.
- **Turn 3 hedges about the doctor's appointment** ("if you applied that"),
  though the memory lists it as applied. Turn 4 then states it correctly.
- **Some internal wording remains.** Turn 4 mentions running `export_calendar`,
  and the replies say "Approve" on "your schedule" where the button is
  **Approve plan**.
- **Draft labels repeat.** Every draft is labelled "from Wed, Nov 25, 2026,
  9:00 AM EST", so the label does not tell the student which draft is meant.

Table formatting: the pipe row under the turn 1 table header was normalized to
`| --- | --- | --- |` so the markdown linter passes; the model's text is
otherwise unchanged.

The [real-model evaluation runs](../agent/real-model/README.md) and the
[smoke check](../smoke/README.md) cover the rest of the real-model work.
The upload transcript in [`docs/intake.md`](../../docs/intake.md#upload-transcript)
is a scripted trace of the intake routes and does not involve a model.

## Recording a transcript

### Scripted scenario (reproducible)

[`scripts/record_transcript.py`](../../scripts/record_transcript.py) runs the
full app (`agent.api:app`) in-process on temporary databases. The scenario
clock is frozen at 09:00 America/New_York on 2026-11-25. The script then:

1. confirms two assignments (CHEM 101 lab report, MATH 201 problem set) and
   imports `examples/classes.ics`;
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
