# Real-model intake extraction runs

Runs of the intake evaluation with grounded model extraction
(`python -m evaluation.intake.run --extractor llm`, see
[`intake/assisted.py`](../../../intake/assisted.py)). These files are records,
not CI inputs: CI compares only the offline rule-based
[`results.json`](../results.json), which is unchanged. A live model is not
reproducible byte for byte, so each run keeps its provider replies.

Each run has two files:

- `*.json` is the scorecard, in the same format as `results.json`, plus
  `model_requests`, `fallbacks`, `dropped_ungrounded` and `dropped_invalid`
  per bundle and split, and an `extractor` block with the provider, model,
  output-token cap, run date and the SHA-256 of the frozen system prompt.
- `*.replies.json` holds every provider reply (HTTP status and JSON body;
  status 0 is a timeout and -1 a connection failure), with reasoning fields
  removed, the key redacted and the account's `user_id` in 429 bodies
  replaced. Anyone can re-score a
  run offline, with no key and no network, through the same HTTP routes:

  ```sh
  python -m evaluation.intake.run \
    --replay evaluation/intake/real-model/2026-12-04-ernie-heldout.replies.json \
    --split held-out --split stress --split real_heldout --output /tmp/replayed.json
  python -m scripts.compare_results \
    evaluation/intake/real-model/2026-12-04-ernie-heldout.json /tmp/replayed.json
  ```

All runs use OpenRouter `:free` models at temperature 0 and cost 0 USD
(the account's `total_usage` stayed 0 after every run). The runner waits 3
seconds before each request; ERNIE runs retried a 429 once after 20 seconds,
and those retries are counted in `model_requests`. Gemini was not used: its
free tier mostly answered 429, 503 or timed out in earlier runs.

## Protocol

1. The prompt and grounding code were developed only on the `development` and
   `real_dev` splits (three live runs, below). Code changes made after a run
   were re-scored from its saved replies, without new requests.
2. The prompt was then frozen (SHA-256
   `11833dd1779eebc32cbda362f4a5812057a1a50ed9ba2058b2143e4474549c90`, commit
   `9964e56`) and `held-out`, `stress` and `real_heldout` were run once. Neither
   the prompt nor the code was changed after seeing those results.
3. The runner parses without a workspace time zone, like the rule-based run, so
   a deadline in a named zone needs review under both readers.

The person who wrote the prompt had read the `real_heldout` failure summary of
the rule-based parser in [../README.md](../README.md) (title and course
conventions), as had the author of the rules. The prompt states the general
labeling policy from that README (the name as written, the course code when
there is one) and nothing specific to a held-out document.

## Development runs (`baidu/ernie-5.5-flash-preview:free`)

| Run | Change before the run | `real_dev` deadline recall | Candidate precision | Assignment recall | Review-flag recall |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 | First prompt; a reasoning budget after the probe below | 0/8 | 67/87 (77.0%) | 67/69 (97.1%) | 59/61 (96.7%) |
| 2 | Skip categories of work and class meetings; a row's date cell takes the time from the work's own "due 11:59 pm" cell | 8/8 | 67/75 (89.3%) | 67/69 (97.1%) | 59/61 (96.7%) |
| 3, live | Ask for one contiguous quote (frozen prompt) | 0/8 | 67/75 (89.3%) | 67/69 (97.1%) | 60/61 (98.4%) |
| 3, re-scored | Accept a `due_text` that spans the row from its date cell | 7/8 | 67/75 (89.3%) | 67/69 (97.1%) | 60/61 (98.4%) |

The `development` split scored 100% on every metric in every run. Run 3,
re-scored, is the committed development record:
[`2026-12-04-ernie-dev.json`](2026-12-04-ernie-dev.json) and its
[replies](2026-12-04-ernie-dev.replies.json). The same prompt at temperature 0
returned a different `due_text` style for the UVA table in each run (the time
alone, the date alone, then the whole row), which is why runs 1 and 3 lost the
8 explicit deadlines until the code read each style. The 8th UVA deadline in
run 3 is missing because the model quoted the Homework 8 row with Exam 3's
date (`Apr 29` instead of `Apr 21`); grounding dropped it as unquoted, which is
the intended behaviour.

A first probe on one `real_dev` bundle returned no answer: the reasoning model
spent all 8,192 output tokens thinking. Extraction now sends OpenRouter's
`reasoning.max_tokens` of 4,096 within a 16,384-token cap.

## Frozen held-out run (`baidu/ernie-5.5-flash-preview:free`)

Record: [`2026-12-04-ernie-heldout.json`](2026-12-04-ernie-heldout.json) and
its [replies](2026-12-04-ernie-heldout.replies.json); 43 requests for 40
bundles (3 retries after a 429), no fallbacks, no dropped items, 0 USD.
The rule-based figures are from [`results.json`](../results.json).

| Split | Reader | Deadline recall | Dated-candidate precision | Candidate precision | Assignment recall | Review-flag recall | False review flags | Spurious drafts |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Held-out | Rules | 11/11 (100%) | 11/11 (100%) | 15/15 (100%) | 15/15 (100%) | 4/4 (100%) | 0 | 0 |
| Held-out | Grounded model | 11/11 (100%) | 11/11 (100%) | 15/15 (100%) | 15/15 (100%) | 4/4 (100%) | 0 | 0 |
| Stress | Rules | 15/18 (83.3%) | 15/15 (100%) | 26/29 (89.7%) | 26/30 (86.7%) | 9/12 (75.0%) | 2 | 3 |
| Stress | Grounded model | 17/18 (94.4%) | 17/18 (94.4%) | 24/29 (82.8%) | 24/30 (80.0%) | 7/12 (58.3%) | 0 | 5 |
| **`real_heldout`** | Rules | 1/39 (2.6%) | 1/33 (3.0%) | 32/139 (23.0%) | 32/162 (19.8%) | 31/123 (25.2%) | 0 | 107 |
| **`real_heldout`** | **Grounded model** | **29/39 (74.4%)** | **29/30 (96.7%)** | **130/172 (75.6%)** | **130/162 (80.2%)** | **97/123 (78.9%)** | **4** | **42** |

What the held-out failures are (read after the run; nothing was changed):

- **Title and course conventions** cost most of the remaining misses. The
  model wrote `warmup` where the label is `HW: warmup` (11 CS 3130 rows),
  `Assignment 1` for `Assignment 1 - Project proposal presentations` (5 SENG
  480A rows) and a course name with a page-title suffix (4 rows). Each such
  draft counts once as spurious and once as missed.
- **4 false review flags** are one table whose date and time sit in separate
  cells with no due cue (`| January 28, 2025 | 11:59 pm | Data Stories 1 |`).
  The table rule only lends a time from the work's own "due" cell, so these
  stayed blank for the student, which is the safe failure.
- **Stress** got worse on candidate precision and review-flag recall for the
  same title reason (`Assignment 3` for `Assignment 3: Adversarial Search`,
  `final exam` for `Final exam`, a lowercase `written homework for Section
  11.4`) and missed
  "Research participation credits", while it pre-filled two more deadlines
  than the rules and left none blank that the labels call explicit.
- **The one wrong dated draft** in each of stress and `real_heldout` has the
  correct deadline under another title (`Assignment 4` for `Assignment 4:
  Reinforcement Learning`; `final project` for `Complete and submit your final
  project in Google Classroom`), not a wrong date.

No model-written date reached a draft: every deadline was computed by the
built-in parser from text that grounding found in the document.

## Frozen prompt, second model (`nvidia/nemotron-3-ultra-550b-a55b:free`)

Record: [`2026-12-04-nemotron-realheldout.json`](2026-12-04-nemotron-realheldout.json)
and its [replies](2026-12-04-nemotron-realheldout.replies.json). The same
frozen prompt and code, run once on `real_heldout` only (the request budget
did not cover the other splits), with `DEADLINE_EXTRACT_TIMEOUT=240` because
this large reasoning model answers slowly, and no retries: 18 requests, no
fallbacks, no dropped items, 0 USD. The prompt was not tuned for this model.

| `real_heldout` | Deadline recall | Dated-candidate precision | Candidate precision | Assignment recall | Review-flag recall | False review flags | Spurious drafts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules | 1/39 (2.6%) | 1/33 (3.0%) | 32/139 (23.0%) | 32/162 (19.8%) | 31/123 (25.2%) | 0 | 107 |
| ERNIE 5.5 Flash | 29/39 (74.4%) | 29/30 (96.7%) | 130/172 (75.6%) | 130/162 (80.2%) | 97/123 (78.9%) | 4 | 42 |
| Nemotron 3 Ultra | 33/39 (84.6%) | 33/34 (97.1%) | 127/180 (70.6%) | 127/162 (78.4%) | 90/123 (73.2%) | 4 | 53 |

## Changes after the frozen runs

An independent code review after the runs found grounding gaps that the runs
did not exercise, and they were fixed: the date is parsed from the document's
own text at the due phrase, keeping a time zone that follows it; a due phrase
cut from inside a number gives no date; a quote must lie within one page; the
table-row rule reads the document's own line, not the model's quote (which
could add tab "cells" or join two rows); a due phrase that stops before "PM"
keeps it; an estimate must lie before the next item's quote and before the
next due cue or date in the document; a title that is not part of its quote
gets a note asking the student to check it; and a replay serves exactly the
recorded attempts of the recorded bundles. The prompt did not change. Re-scoring all three records from their
saved replies with the final code reproduces every number above exactly.
