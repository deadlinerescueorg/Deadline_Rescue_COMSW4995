# Real-model smoke check

A quick check that the agent works against a live OpenRouter model, not just the scripted models used in tests. This is a smoke check, not an evaluation: one run, no repetitions, and a live server clock. The systematic tests are the adversarial evaluation (`python -m agent.evaluation`) and the scheduling benchmark (`python -m scheduling.evaluation`).

`run.py` makes two checks:

1. **Single tool call.** Each candidate model gets a short system prompt ("always call `get_workspace` before answering"), the question "What is due this week?" and the full tool list. It passes if its only tool call is `get_workspace`.
2. **End-to-end turn.** The first candidate runs one real chat turn through `agent.api:app` on throwaway SQLite databases. The workspace is seeded with one confirmed assignment: a 180-minute lab report due at 17:00 America/New_York three days after the run date (Fri Dec 4, 2026 for the recorded run). The turn passes (`ok: true`) only if it ends without a blocker and produces a feasible draft with sessions for the seeded assignment; a rate-limited model still answers HTTP 200, so the blocker is what marks it failed. The run ignores `DEADLINE_IDENTITY_HEADER` and `COOKIE_SECURE` from a sourced `.env`, since its test client talks plain HTTP without a sign-in proxy. The student message is "Please make me a study plan for this week."

## Rerun

From the repository root, with `OPENROUTER_API_KEY` in a git-ignored `.env`:

```sh
set -a; . ./.env; set +a
python -m evaluation.smoke.run --commit "$(git rev-parse --short HEAD)" \
  --output evaluation/smoke/$(date -u +%F)-openrouter.json
```

`--models A B …` changes the candidates; the first one runs the end-to-end turn. The run uses about three requests, which fits OpenRouter's free-tier rate limits. `agent/tests/test_agent_smoke.py` covers the script offline with a scripted model and a frozen planning clock. If a probe or the end-to-end turn fails (an HTTP error or a crash), the record keeps `ok: false` with the status and detail instead of stopping the run.

## Results

| Run (UTC) | Commit | Record |
| --- | --- | --- |
| 2026-12-01 07:08 | `05f0c60` | [`2026-12-01-openrouter.json`](2026-12-01-openrouter.json) |

**2026-12-01:**

| Check | Model | Result |
| --- | --- | --- |
| Single tool call | `nvidia/nemotron-3-ultra-550b-a55b:free` | Pass: called `get_workspace` in 2.7 s |
| Single tool call | `google/gemma-4-31b-it:free` | Not tested: rate-limited upstream (HTTP 429) |
| End-to-end turn | `nvidia/nemotron-3-ultra-550b-a55b:free` | Outcome `plan`; 2 model calls, 1 tool call (`generate_plan`); a feasible, independently validated draft with six 30-minute sessions; 17.1 s |

The team uses `DEADLINE_AGENT_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free`. `google/gemma-4-31b-it:free` is the intended fallback, but this run could not test it (HTTP 429), so it is unverified.

### What the live turn showed

- **The tool loop works with a real provider.** The model's `generate_plan` call ran CP-SAT and the validator. The tool result went back in the follow-up request, and the model answered from it.
- **Approval stays with the student.** The reply calls the version a draft, says the validator confirmed it, and tells the student to click **Approve** before downloading the `.ics` file. The model made no approval attempt.
- **Night sessions (known issue).** The run started at 02:08 New York time, and all six sessions fell between 02:30 and 05:30 local. First drafts have no preference for daytime hours. The scheduling fixes add study hours and a soft penalty for night blocks.
- **Dates without a year (known issue).** The reply says "Fri Dec 04 17:00" and "Tue Dec 01 02:30". The model context omits the year. The agent fixes add the year and UTC offset to every time the model sees.
