# Assignment and calendar evaluation

Run from the repository root after installing `requirements-dev.txt`:

```sh
python -m evaluation.intake.run --output /tmp/intake-results.json
diff -u evaluation/intake/results.json /tmp/intake-results.json
python -m evaluation.intake.run --split stress   # one split, printed to stdout
python -m evaluation.intake.run --help
python -m evaluation.intake.make_pdfs             # rebuild the stress-split PDFs
```

## Corpus

The [manifest](bundles.json) has three splits.

- **Development (bundles 1–12) and held-out (13–24).** Unchanged from the first evaluation so earlier results stay comparable. These are short templated documents (two to five lines), each split with six pasted inputs and six single-page selectable-text PDFs (made once with ReportLab). Six bundles contain two courses. They have no distractor dates, and both splits reuse the same six calendar fixtures (weekly recurrence, exclusions, overlaps, floating local time, all-day and transparent events).
- **Stress (25–34), added later.** Ten realistic multi-paragraph syllabus excerpts with distractors: office hours, lecture and holiday dates, room numbers and standards (“CSB 451”, “ISO 8601”), policy sentences that contain due cues (“Late work is due within 48 hours”) and exam sessions. Phrasings vary: “by 11:59 p.m. on …”, “11:59 PM on …”, “(ET)”, “Eastern”, “PT”, 24-hour and ISO times, “noon”, bare “9:00” and ambiguous numeric dates. Three bundles are multi-page PDFs (two, two and three pages) whose gold labels record the page of each assignment. They are generated deterministically with pypdf by [make_pdfs.py](make_pdfs.py), since ReportLab is not a project dependency. The split has 30 gold assignments: 18 with an explicit local deadline and 12 that need review. It adds two calendar fixtures used by no other split: `override.ics` (a weekly Pacific-time seminar with one occurrence moved by RECURRENCE-ID) and `mixed.ics` (floating daily events, a cancelled event and a DURATION event clipped at the window end). It also reuses four of the original fixtures.

Gold labels follow the system's policy. A deadline counts as explicit only with a year, an unambiguous date order, a local clock time with AM/PM or an unambiguous 24-hour time, and no time zone. Titles are the assignment name as written, without the due phrase.

**Protocol for the stress split.** The stress bundles and gold labels were written and committed (commit `ab2d67a`) before the parser fixes in this change. The pre-fix scorecard is kept in [results-stress-before-fixes.json](results-stress-before-fixes.json). The parser fixes implement the findings of an independent code review (AM/PM handling, zone names, course-code context, heading titles, mid-line due cues). They were not chosen from stress results, and the parser was not changed after the post-fix stress run. Two later review fixes (`12 AM` is left for review like `midnight`, and a zone after a comma such as `11:59 PM, Eastern` is recognized) came from a second code review, not from stress results, and left every recorded score unchanged. A third change came from a UI walkthrough with a realistic syllabus, not from any split: when the client passes the workspace `timezone`, deadlines in a named zone (“11:59 PM ET”) are converted instead of left for review, and a stated effort (“Expect about 4 hours”) pre-fills the effort field. The runner still parses without `timezone`, matching these labels' policy that a zoned deadline needs review, and it does not score effort, so every recorded score is unchanged. The conversion rules are tested in `intake/tests/test_zones_effort.py`.

## Method

The runner calls the real HTTP routes in-process with isolated workspaces and a temporary SQLite database. It scores the parser's drafts against the labels **before** any correction:

- **Deadline recall** is the share of gold explicit deadlines that were pre-filled with the exact (course, title, local deadline).
- **Dated-candidate precision** is the share of pre-filled drafts that are correct. This is the precision reported in the first evaluation. It ignores drafts left blank.
- **Candidate precision** is the share of *all* drafts that match a gold assignment by course and title. Spurious drafts, such as office hours or a policy sentence, count against it even when undated.
- **Assignment recall** is the share of gold assignments with a matching draft.
- **Review-flag recall** is the share of gold assignments that need review and whose draft was left blank and flagged. **False review flags** count drafts left blank although the gold label has an explicit deadline.
- **Page attribution** is the share of matched PDF drafts that report the gold page.

The runner then replays the gold records as the student's reviewed confirmation, imports the bundle's calendar and reads the workspace back with a fresh client. **Round-trip checks** compare every saved field (including UTC conversion and source excerpt) and every busy interval against a separate UTC oracle. They show that confirmed data persists unchanged. They do not measure extraction, because the replayed records are the gold labels.

## Results

Each cell gives correct / n and the percentage.

| Split | Deadline recall | Dated-candidate precision | Candidate precision | Assignment recall | Review-flag recall | False review flags | Spurious drafts | Page attribution (PDF) | Task round-trip | Calendar round-trip |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Development | 10/10 (100%) | 10/10 (100%) | 15/15 (100%) | 15/15 (100%) | 5/5 (100%) | 0 | 0 | 6/6 (100%) | 12/12 | 12/12 |
| Held-out | 11/11 (100%) | 11/11 (100%) | 15/15 (100%) | 15/15 (100%) | 4/4 (100%) | 0 | 0 | 6/6 (100%) | 12/12 | 12/12 |
| Stress, before fixes | 10/18 (55.6%) | 10/15 (66.7%) | 18/33 (54.5%) | 18/30 (60.0%) | 4/12 (33.3%) | 2 | 15 | 4/4 (100%) | 10/10 | 10/10 |
| **Stress, after fixes** | **13/18 (72.2%)** | **13/15 (86.7%)** | **22/31 (71.0%)** | **22/30 (73.3%)** | **7/12 (58.3%)** | **2** | **9** | **7/7 (100%)** | **10/10** | **10/10** |

The templated splits still score 100%, but they measure regression on easy inputs. **On the realistic stress split the extractor is well below 90% on every extraction metric.** Deadline recall is 72.2% and only 71.0% of drafts correspond to a real assignment. The student review step stays essential. Each draft shows its source excerpt and the deadline is left blank whenever the parser is unsure.

Both wrong pre-filled deadlines in the stress split have the right date and time, but the title keeps the verb before “due” (“Homework 4 is”, “Peer feedback letters are”). The remaining stress-split failures fall into these groups:

- **Titles (6 of the 9 unmatched drafts).** “X is due …” and “X are due …” keep the verb in the title (four drafts). Exam lines without a due cue use the whole sentence as the title (two drafts). These assignments are found, but they count as both an unmatched draft and a missed assignment.
- **Non-assignments (3 drafts).** Lines with an assignment noun or a dated due cue are drafted although they are not assignments: “All lab reports must follow …”, “Exam review sessions …” and “Problem sets are due at the start of lecture. Midterm grades will be posted by Nov 24, 2026.”
- **Absorbed distractor lines.** A following line with another date is appended to the previous assignment, which then reports multiple dates. Examples are a cancelled-lecture notice after “Project proposal” and an office-hours move after “Problem Set 7”. This caused both false review flags.
- **Missed assignments (2).** “WebWork 12” (name, then an “Opens:” line, then “Due:”) is absorbed into the preceding homework reminder. “Research participation credits must be completed by …” has no due cue, so it is not detected.

Calendar fixtures round-trip in every split, including the RECURRENCE-ID override across zones and the clipped DURATION event. Accuracy on independently collected syllabi, complex layouts or unfamiliar calendar exports is still unmeasured. The stress split was written by the same team that wrote the parser.

[Per-bundle and per-split results](results.json)
