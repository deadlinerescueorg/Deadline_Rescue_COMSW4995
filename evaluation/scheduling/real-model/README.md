# Real-model scheduling baselines

These records are not deterministic and CI does not compare them. They must
not replace [`../results.json`](../results.json), which CI reruns offline.

## 2026-12-02: single-shot baseline, held-out split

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

## 2026-12-03: repair loop versus single shot, three models, held-out split

- Records: `2026-12-03-repair-heldout-{nemotron,ernie,lightning}.json`
- Models: `nvidia/nemotron-3-ultra-550b-a55b:free`,
  `baidu/ernie-5.5-flash-preview:free`, `nvidia/nemotron-3.5-lightning:free`,
  all at temperature 0 with 4,096 max tokens.
- Code: `85d49d0` on branch `eval/baselines-ablations-multimodel` (merged as
  PR #57).
- Command:

  ```sh
  set -a; . ./.env; set +a
  python -m evaluation.scheduling --split held_out --baseline-model MODEL \
    --baseline-mode repair --min-call-interval 10 \
    --output 2026-12-03-repair-heldout-SLUG.json
  python -m scripts.aggregate_runs scheduling --markdown evaluation/scheduling/real-model/*.json
  ```

`--baseline-mode repair` sends the single-shot request first, unchanged.
When a plan arrives, the independent validator's findings (or the parser's
error) go back to the model verbatim, and it may retry up to K=2 times. The
same rules score the final answer. The first attempt is also scored on its
own as the single-shot result (`first_attempt`), so each record pairs single
shot and repair on the same replies. A reply with no content (for example, a
truncated one) carries no plan to give feedback on, so it is not retried.

| Held-out (40 cases, 24 feasible) | Complete valid plans, single to repair | Correct status, single to repair | Invalid plans claimed valid | Requests (mean attempts) | Median wall time per case (single) |
| --- | --- | --- | --- | --- | --- |
| CP-SAT system | 24/24 | 40/40 | 0 | 0 model requests | 1.86 ms (offline `results.json`) |
| `nemotron-3-ultra-550b-a55b` | 18/24 to 23/24 | 32/40 to 37/40 | 0 | 46 (1.15) | 50.6 s |
| `ernie-5.5-flash-preview` | 21/24 to 22/24 | 37/40 to 38/40 | 0 | 41 (1.03) | 11.5 s |
| `nemotron-3.5-lightning` | 0/24 to 0/24 | 0/40 to 0/40 | 0 | 40 (1.00) | 28.6 s |

- **The repair loop helps, but does not reach the solver.** Validator
  feedback lifted nemotron by 5 plans and 5 statuses, with 6 extra requests.
  Ernie was already close and gained 1 of each.
- **Lightning produced no usable reply.** All 40 replies were
  `invalid_response`. One diagnostic request on the first held-out case
  showed the cause: the model spent all 4,096 completion tokens on reasoning
  (`finish_reason: length`, `reasoning_tokens: 4096`) and returned empty
  content. Neither mode could repair that. A larger token cap or a reasoning
  limit might change the result, but it would no longer be the same baseline.
- **The same model differs between runs.** Nemotron's single shot was 14/24 on
  2026-12-02 and 18/24 on 2026-12-03 (its first repair attempts). The
  2026-12-02 run also predates the 180 s total deadline.
- Wall time per case includes pacing (10 s between requests) and waits after
  HTTP 429 (7 for ernie). It is an upper bound on model latency. The agent
  runs measure per-call latency directly
  ([agent records](../../agent/real-model/README.md)).
- One run per model, free tier, held-out split only.

## 2026-12-03: single-shot baseline, development and stress splits

- Records: `2026-12-03-baseline-development-nemotron.json`,
  `2026-12-03-baseline-stress-nemotron.json`
- Model: `nvidia/nemotron-3-ultra-550b-a55b:free`, temperature 0, 4,096 max
  tokens, single shot, run from `main` around `e3e5edc` (Python 3.12.3).
- Commands (one per split):

  ```sh
  python -m evaluation.scheduling --split development \
    --baseline-model nvidia/nemotron-3-ultra-550b-a55b:free --output FILE
  python -m evaluation.scheduling --split stress \
    --baseline-model nvidia/nemotron-3-ultra-550b-a55b:free --output FILE
  ```

| Split | CP-SAT system | Single-shot nemotron |
| --- | --- | --- |
| Development (20 cases, 12 feasible) | 12/12 valid plans, 20/20 status | 8/12 valid plans, 16/20 status, 1 invalid plan claimed valid (`progress-02`, validator code `effort`), 2 `invalid_response`, 1 `provider_timeout`; median 47.0 s per case |
| Stress (12 cases, 8 feasible) | 8/8 valid plans, 12/12 status | 0/8 valid plans, 0/12 status: all 12 were `invalid_response`; median 59.9 s per case |

No stress reply parsed as a completion with content, and no usage was
recorded, so the harness kept no direct evidence of the cause. The likeliest
cause is the one confirmed for lightning above: the 4,096-token cap spent on
reasoning over 25 to 30 tasks. That is unconfirmed for these runs.
