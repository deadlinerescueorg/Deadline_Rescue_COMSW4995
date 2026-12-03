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

The [manifest](bundles.json) has four splits.

- **Development (bundles 1–12) and held-out (13–24).** Unchanged from the first evaluation so earlier results stay comparable. These are short templated documents (two to five lines), each split with six pasted inputs and six single-page selectable-text PDFs (made once with ReportLab). Six bundles contain two courses. They have no distractor dates, and both splits reuse the same six calendar fixtures (weekly recurrence, exclusions, overlaps, floating local time, all-day and transparent events).
- **Stress (25–34), added later.** Ten realistic multi-paragraph syllabus excerpts with distractors: office hours, lecture and holiday dates, room numbers and standards (“CSB 451”, “ISO 8601”), policy sentences that contain due cues (“Late work is due within 48 hours”) and exam sessions. Phrasings vary: “by 11:59 p.m. on …”, “11:59 PM on …”, “(ET)”, “Eastern”, “PT”, 24-hour and ISO times, “noon”, bare “9:00” and ambiguous numeric dates. Three bundles are multi-page PDFs (two, two and three pages) whose gold labels record the page of each assignment. They are generated deterministically with pypdf by [make_pdfs.py](make_pdfs.py), since ReportLab is not a project dependency. The split has 30 gold assignments: 18 with an explicit local deadline and 12 that need review. It adds two calendar fixtures used by no other split: `override.ics` (a weekly Pacific-time seminar with one occurrence moved by RECURRENCE-ID) and `mixed.ics` (floating daily events, a cancelled event and a DURATION event clipped at the window end). It also reuses four of the original fixtures.
- **Real (35–49), added last.** Fifteen excerpts of real course pages, none written by the team: schedule tables (UVA, UIC CSV, UBC Markdown, a Grinnell calendar), assignment lists (Northern Arizona, Carleton), prose syllabi (Harvard CS50x, Toronto, Michigan) and five MIT OpenCourseWare pages kept as precision checks because they give deadlines only as rules or as "Problem Set 3 Due" in a week table. Only excerpts relevant to deadlines are committed, and only from sources that state an open license (CC BY-NC-SA 4.0, CC BY-NC 4.0, CC BY-SA 4.0 or CC BY 4.0). Each bundle's `source` block records the title, URL, license, attribution, retrieval date (all 2026-12-02) and a `changes` note that lists every edit. The split has 69 gold assignments, of which 8 (UVA Homework 1 to 8) state a full local deadline and 61 need review, because real syllabi seldom print a year beside each date. Six bundles have no gold assignment and measure spurious drafts. Selection, licensing rejections and every labeling decision are in [real-dev-labeling-notes.md](real-dev-labeling-notes.md). Calendars are paired round-robin with the existing fixtures and affect only the round trip.

Gold labels follow the system's policy. A deadline counts as explicit only with a year, an unambiguous date order, a local clock time with AM/PM or an unambiguous 24-hour time, and no time zone. Titles are the assignment name as written, without the due phrase.

**Protocol for the real split.** The labels were committed first (commit `9dd71ab`, labels only, before the extractor ran on any of the text). The first scorecard is kept in [results-real-dev-before-fixes.json](results-real-dev-before-fixes.json). The parser fixes that followed (below) are general layout rules, each with a failing unit test written first on invented text of the same shape ([test_real_layouts.py](../../intake/tests/test_real_layouts.py)). They were chosen after reading which kinds of lines failed, so the post-fix `real` numbers are **not** a clean held-out measurement; the pre-fix numbers are. The gold labels were not changed after scoring. The same rules also changed the stress split (see the table), which is why its row is marked.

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
| Stress, after the first fixes | 13/18 (72.2%) | 13/15 (86.7%) | 22/31 (71.0%) | 22/30 (73.3%) | 7/12 (58.3%) | 2 | 9 | 7/7 (100%) | 10/10 | 10/10 |
| Stress, after the real-split fixes | 15/18 (83.3%) | 15/15 (100%) | 26/29 (89.7%) | 26/30 (86.7%) | 9/12 (75.0%) | 2 | 3 | 8/8 (100%) | 10/10 | 10/10 |
| Real, before fixes | 0/8 (0%) | 0/0 (n/a) | 7/78 (9.0%) | 7/69 (10.1%) | 7/61 (11.5%) | 0 | 71 | n/a | 15/15 | 15/15 |
| **Real, after fixes** | **8/8 (100%)** | **8/8 (100%)** | **66/85 (77.6%)** | **66/69 (95.7%)** | **58/61 (95.1%)** | **0** | **19** | n/a | **15/15** | **15/15** |

The templated splits still score 100%, but they measure regression on easy inputs. The student review step stays essential: each draft shows its source excerpt and the deadline is left blank whenever the parser is unsure.

**Real split.** Before any fix the extractor found 7 of 69 gold assignments and 7 of 78 drafts were real, so it fell far below the 90% target. The causes were structural, not date arithmetic: pipe, CSV and calendar rows became one giant title (or a title from the wrong cell), a lone “Due” line took the topic above it as its title, Markdown markup and a trailing “(” stayed in titles, “Daily Homework 1: Read …” kept its whole description, and `hw1` or “Midterm” were not recognised as work. After the fixes the real split is **above 90% on deadline recall (8/8), dated-candidate precision (8/8), assignment recall (95.7%) and review-flag recall (95.1%), and below 90% on candidate precision (77.6%, 19 spurious drafts of 85)**. Read these with three caveats.

- The 8 explicit deadlines all come from one document (UVA). Real syllabi almost never print a year beside each date, so by the policy of asking when anything is missing, 61 of 69 gold assignments must stay blank, and the extractor leaves all of them blank (0 false review flags). Recall on explicit deadlines is therefore thin evidence; assignment recall and review-flag recall carry more weight.
- The fixes were designed after seeing which lines failed, so the post-fix numbers are optimistic. The extractor has not been tested on any further unseen real document.
- The 19 spurious drafts are mostly headings and sentences that name work without assigning it: the headings “Daily Homework”, “Final Project” and “Applied Molecular Biology Lab”; the sentences “Problem sets are programming assignments”, “The project will consist of the following major parts (due dates …)”, “Post-lab notebook entries can be revised …” and the CS50x sentence that gives one deadline for the whole course; “Pre-Lab: …” and “Post-Lab: …” rules; four “Problem Set N Due” cells of the MIT 6.006 calendar (no date, so the labels do not count them, although listing them for review is arguably useful); a word-count line above a due line (“2,000-2,500 words, …”); and rows the labels do not count as assignments: a lab session, a postponed duplicate, a timed final-exam slot and a book-presentation slot. The 3 missed assignments are the paraphrased “Complete the course” (CS50x names no assignment), a title two lines above its “Due” line, and “Daily Homework 3”, whose four-word description stays in the title.

**Parser changes made after the real split** (`intake/documents.py`, `intake/layout.py`; unit tests in `intake/tests/test_real_layouts.py`). Each is a general rule:

- Markdown emphasis, heading marks, quotes and bullets are removed before titles and course headings are read. A `#` heading with a course code after an institution prefix sets the course, and `Course: CS 377 — Name` gives the code alone.
- A title ends at the due cue, at the date, after a list number and first sentence, or at the label of “Homework 1: Read the syllabus and …” when a long description follows the colon. A trailing “is” or “on” and an open bracket are dropped. This also fixes the stress-split titles “Homework 4 is” and exam lines without a due cue.
- A pipe or tab row names its work with the cell that carries the due cue, else the first cell with an assignment noun. A row's date cell and a “due 11:59 pm” note in the same row give a deadline; prose never borrows a date like this. A table whose header has a work column and a date column (`Assessment | Due date`, `Date,Due`) lists one assignment per non-empty work cell and takes the deadline from the date cell only.
- A lone “Due” line names the work on the next line instead of the line above. A sentence that starts with “Due” and gives no date or time (“Due dates will be listed in Canvas”) no longer takes the line above as its title.
- Cancelled rows and exam review sessions are not assignments. A line with “must”, “no”, “there will” and similar policy wording, or whose assignment noun is not among its first four words, does not start a candidate unless it has a dated due cue. `hw1`, `pset2` and “Midterm” count as work.

Effect on earlier splits: development and held-out are unchanged at 100%. The stress split improved in every extraction metric and no bundle got worse (before-and-after per bundle in git history of `results.json`): deadline recall 13/18 to 15/18, dated precision 13/15 to 15/15, spurious drafts 9 to 3, page attribution 7/7 to 8/8. The remaining stress failures are an assignment line absorbed by a following line with another date (two false review flags), “WebWork 12”, “Research participation credits …” and a final exam described in prose.

Calendar fixtures round-trip in every split, including the RECURRENCE-ID override across zones and the clipped DURATION event. Accuracy on documents the parser has not been fitted to is still unmeasured: the real split is only fifteen excerpts from ten institutions, most of them in English-language computing courses, and the parser was adjusted after scoring it. Scanned PDFs, multi-column PDF layouts and calendar exports from other systems are untested. The stress split was written by the same team that wrote the parser.

[Per-bundle and per-split results](results.json)
