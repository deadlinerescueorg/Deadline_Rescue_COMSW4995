# Real-model scheduling baseline

Single-shot LLM baseline on the 40 held-out scheduling scenarios, run on
2026-12-02 against `main` at commit `91f7fa0`. The model received the same
confirmed inputs as the planner and returned `status` and `sessions` in one JSON
request per case; the independent validator scored it with the same rules as the
CP-SAT system.

- Result: `2026-12-02-baseline-heldout-nemotron.json`
- Model: `nvidia/nemotron-3-ultra-550b-a55b:free` via OpenRouter, temperature 0,
  4096 max tokens.
- Requests: 40 (plus 3 for a smoke probe); no request hit the daily cap. Ten
  responses were not valid plans (`invalid_response`). The free tier reports cost 0.
- Command: `python -m evaluation.scheduling --split held_out --baseline-model
  nvidia/nemotron-3-ultra-550b-a55b:free --output /tmp/baseline-heldout.json`

This file is not deterministic and is not compared by CI. It must not replace
[`../results.json`](../results.json), which CI reruns offline. Only the held-out
split was run; the development and stress splits were not.

Timeout caveat: this run predates the total-deadline fix. Its recorded
`timeout_seconds: 30` was an httpx per-phase limit that OpenRouter's keep-alive
bytes kept resetting, so it was not enforced on the whole request (median
latency 56.8 s, p95 113 s). The result file is unchanged. Later runs enforce a
180 s total deadline and record it as `total_timeout_seconds`.
