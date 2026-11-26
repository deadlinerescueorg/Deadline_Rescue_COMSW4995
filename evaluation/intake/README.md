# Assignment and calendar evaluation

Run from the repository root after installing `requirements-dev.txt`:

```sh
python -m evaluation.intake.run > /tmp/intake-results.json
diff -u evaluation/intake/results.json /tmp/intake-results.json
```

The [manifest](bundles.json) pairs 24 synthetic assignment documents with six reusable calendar fixtures. The first 12 bundles are development cases and the last 12 are the held-out split. Each split includes six pasted inputs and six real selectable-text PDFs. Six bundles contain two courses. The calendars cover weekly recurrence, exclusions, overlaps, floating local time, all-day commitments and transparent events. Both splits reuse the same six calendar patterns.

The runner calls the real HTTP routes in-process with isolated workspaces and a temporary SQLite database. It scores each extracted (course, title, local deadline) tuple against the labels **before** correction. It then simulates review from the annotations, confirms the records, imports the calendar, and opens a fresh client with the same cookie. Saved-task exact match checks every task and field, including source excerpt, UTC conversion and effort. Calendar exact match checks every start, end and filename against a separate UTC oracle.

| Split | Explicit local deadlines, correct / expected | False positives | Precision | Recall | Correct clarification flags | Exact saved task sets | Exact calendar sets |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Development | 10 / 10 | 0 | 100% | 100% | 5 / 5 | 12 / 12 | 12 / 12 |
| Held-out | 11 / 11 | 0 | 100% | 100% | 4 / 4 | 12 / 12 | 12 / 12 |

A deadline requires an explicit year, unambiguous date order and local clock time to qualify for automatic extraction. The two examples with an explicit foreign or named time zone are labeled for review under the system's policy. If both are counted as explicit deadlines requiring automatic normalization, recall is 21/23 (91.3%) overall. No corrected deadline contributes to extraction credit.

The first run exposed a course-code bug on development examples such as HIST UN2001. The parser retained only UN2001. The final scores use the two-letter course-prefix fix. Both splits were executed before and after that fix, so these results are regression evidence on a fixed synthetic corpus. Accuracy on independently collected syllabi, complex layouts or unfamiliar calendar exports is still unmeasured. [Per-bundle results](results.json)
