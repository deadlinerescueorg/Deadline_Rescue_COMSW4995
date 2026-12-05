# Assignment and calendar evaluation

Run from the repository root after installing `requirements-dev.txt`:

```sh
python -m evaluation.intake.run --output /tmp/intake-results.json
diff -u evaluation/intake/results.json /tmp/intake-results.json
python -m evaluation.intake.run --split stress   # one split, printed to stdout
python -m evaluation.intake.run --help
python -m evaluation.intake.make_pdfs             # rebuild the stress-split PDFs
# Grounded model extraction on your own OpenRouter key (see below):
python -m evaluation.intake.run --extractor llm --provider openrouter \
  --api-key-env OPENROUTER_API_KEY --model baidu/ernie-5.5-flash-preview:free \
  --split real_heldout --retries 1 --record /tmp/replies.json
python -m evaluation.intake.run --replay /tmp/replies.json --split real_heldout
```

## Corpus

The [manifest](bundles.json) has these splits.

- **Development (bundles 1–12) and held-out (13–24).** Unchanged from the first evaluation so earlier results stay comparable. These are short templated documents (two to five lines), each split with six pasted inputs and six single-page selectable-text PDFs (made once with ReportLab). Six bundles contain two courses. They have no distractor dates, and both splits reuse the same six calendar fixtures (weekly recurrence, exclusions, overlaps, floating local time, all-day and transparent events).
- **Stress (25–34), added later.** Ten realistic multi-paragraph syllabus excerpts with distractors: office hours, lecture and holiday dates, room numbers and standards (“CSB 451”, “ISO 8601”), policy sentences that contain due cues (“Late work is due within 48 hours”) and exam sessions. Phrasings vary: “by 11:59 p.m. on …”, “11:59 PM on …”, “(ET)”, “Eastern”, “PT”, 24-hour and ISO times, “noon”, bare “9:00” and ambiguous numeric dates. Three bundles are multi-page PDFs (two, two and three pages) whose gold labels record the page of each assignment. They are generated deterministically with pypdf by [make_pdfs.py](make_pdfs.py), since ReportLab is not a project dependency. The split has 30 gold assignments: 18 with an explicit local deadline and 12 that need review. It adds two calendar fixtures used by no other split: `override.ics` (a weekly Pacific-time seminar with one occurrence moved by RECURRENCE-ID) and `mixed.ics` (floating daily events, a cancelled event and a DURATION event clipped at the window end). It also reuses four of the original fixtures.
- **Real development, `real_dev` (35–49).** **This split was used to develop the parser, so its scores are not a measure of accuracy on new documents.** Fifteen excerpts of real course pages, none written by the team: schedule tables (UVA, UIC CSV, UBC Markdown, a Grinnell calendar), assignment lists (Northern Arizona, Carleton), prose syllabi (Harvard CS50x, Toronto, Michigan) and five MIT OpenCourseWare pages kept as precision checks because they give deadlines only as rules or as "Problem Set 3 Due" in a week table. Only excerpts relevant to deadlines are committed, and only from sources that state an open license (CC BY-NC-SA 4.0, CC BY-NC 4.0, CC BY-SA 4.0 or CC BY 4.0). Each bundle's `source` block records the title, URL, license, attribution, retrieval date (all 2026-12-02) and a `changes` note that lists every edit. The split has 69 gold assignments, of which 8 (UVA Homework 1 to 8) state a full local deadline and 61 need review, because real syllabi seldom print a year beside each date. Six bundles have no gold assignment and measure spurious drafts. Selection, licensing rejections and every labeling decision are in [real-dev-labeling-notes.md](real-dev-labeling-notes.md). Calendars are paired round-robin with the existing fixtures and affect only the round trip.
- **Real held-out, `real_heldout` (50–67), added after the parser fixes.** Eighteen excerpts from sources not used anywhere else (course pages and syllabi from Georgia State, Minnesota, Utah, UVA, York College, Dickinson, UC Davis, UBC, UVic, Tufts, Pomona, Memorial University, Berea College, an instructor's course site and MIT OpenCourseWare; the full list is in the manifest), each carrying CC BY, CC BY-SA, CC BY-NC or CC BY-NC-SA text that is recorded with its URL, license evidence and retrieval date (2026-12-02) in the bundle's `source` block. The split has 162 gold assignments, of which **39 are explicit local deadlines in only 4 documents** (the target was 30 in at least 8): the openly licensed course pages that print a year and a clock time on the same line are almost all by one author (two Georgia State assignment lists, 32 deadlines). Two bundles are precision checks with no gold assignment. The sources, licensing rejections and every labeling decision are in [real-heldout-labeling-notes.md](real-heldout-labeling-notes.md). **The parser was never changed in response to this split.**
- **Spanish, `spanish` (68–79), added with the Spanish syllabus reader.** Twelve short synthetic documents written by the team, text only, covering Spanish month and weekday names with and without accents and in any case, `a las 23:59`, `11:59 p. m.`, `antes de las 9` with and without `de la mañana`, `medianoche`, `mediodía`, `hora del este`, day-first numeric dates, yearless dates under `Otoño 2026`, `el próximo viernes` and `semana 3`, a Markdown table with Spanish headers, and noise (office hours, a registrar deadline, a review session, a cancelled class). One bundle is mostly English with a Spanish assignment name and checks that its `07/12/2026` stays ambiguous. The split has 35 gold assignments, 24 with an explicit local deadline and 11 that need review. It reuses the existing calendar fixtures. See [the Spanish split](#spanish-split).

Gold labels follow the system's policy. A deadline counts as explicit only with a year, an unambiguous date order, a local clock time with AM/PM or an unambiguous 24-hour time, and no time zone. Titles are the assignment name as written, without the due phrase.

**Protocol for `real_dev`.** The labels were committed first (commit `9dd71ab`, labels only, before the extractor ran on any of the text). The first scorecard is kept in [results-real-dev-before-fixes.json](results-real-dev-before-fixes.json). The parser fixes that followed (below) are general layout rules, each with a failing unit test written first on invented text of the same shape ([test_real_layouts.py](../../intake/tests/test_real_layouts.py)). They were chosen after reading which kinds of lines failed, so **the post-fix `real_dev` numbers are development scores and are not a held-out measurement**; only the pre-fix numbers were. A second round of precision rules (headings, descriptive sentences, registrar deadlines, recurring-time rules, length lines and numbered labels; [test_precision.py](../../intake/tests/test_precision.py)) was likewise chosen from the `real_dev` spurious drafts alone. The gold labels were not changed after scoring. The same layout rules also changed the stress split (see the table), which is why its row is marked.

**Protocol for `real_heldout`.** Sources were found and the labels written from the text alone, and the labels were committed (commit `c8ec468`, labels only) before the extractor was run on any of the text. The first run is kept in [results-real-heldout-first-run.json](results-real-heldout-first-run.json). One harness fix preceded it, made before any extraction score was read: the first attempt stopped in the confirm-route replay because the Dickinson table had 33 gold tasks and the route accepts 30, so its last two rows were dropped from the excerpt and the labels (commit `c92a2c1`). The parser was **not** changed on the basis of any `real_heldout` result. The `intake/` precision rules in the previous paragraph were written from `real_dev` before the split was re-run; the final run after them is the second held-out row in the table and moved it by one draft. The labels were not changed after scoring, including the title and course conventions discussed below that cost the parser most of its explicit-deadline matches.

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
| Stress, after the `real_dev` layout fixes | 15/18 (83.3%) | 15/15 (100%) | 26/29 (89.7%) | 26/30 (86.7%) | 9/12 (75.0%) | 2 | 3 | 8/8 (100%) | 10/10 | 10/10 |
| `real_dev`, before fixes | 0/8 (0%) | 0/0 (n/a) | 7/78 (9.0%) | 7/69 (10.1%) | 7/61 (11.5%) | 0 | 71 | n/a | 15/15 | 15/15 |
| `real_dev`, after the layout fixes (development data) | 8/8 (100%) | 8/8 (100%) | 66/85 (77.6%) | 66/69 (95.7%) | 58/61 (95.1%) | 0 | 19 | n/a | 15/15 | 15/15 |
| `real_dev`, after the precision rules (development data) | 8/8 (100%) | 8/8 (100%) | 68/75 (90.7%) | 68/69 (98.6%) | 60/61 (98.4%) | 0 | 7 | n/a | 15/15 | 15/15 |
| **`real_heldout`, first run (headline)** | **1/39 (2.6%)** | **1/33 (3.0%)** | **32/140 (22.9%)** | **32/162 (19.8%)** | **31/123 (25.2%)** | **0** | **108** | n/a | **18/18** | **18/18** |
| `real_heldout`, after the `real_dev` precision rules | 1/39 (2.6%) | 1/33 (3.0%) | 32/139 (23.0%) | 32/162 (19.8%) | 31/123 (25.2%) | 0 | 107 | n/a | 18/18 | 18/18 |
| `spanish`, before the Spanish rules (synthetic) | 1/24 (4.2%) | 1/1 (100%) | 2/4 (50.0%) | 2/35 (5.7%) | 1/11 (9.1%) | 0 | 2 | n/a | 12/12 | 12/12 |
| `spanish`, after the Spanish rules (synthetic, optimistic) | 24/24 (100%) | 24/24 (100%) | 35/35 (100%) | 35/35 (100%) | 11/11 (100%) | 0 | 0 | n/a | 12/12 | 12/12 |

The templated splits still score 100%, but they measure regression on easy inputs. The student review step stays essential: each draft shows its source excerpt and the deadline is left blank whenever the parser is unsure.

**Held-out result.** On documents the parser was not fitted to, it falls far below the 90% target on every extraction metric: 1 of 39 explicit deadlines (2.6%), 19.8% assignment recall, 22.9% candidate precision (32 of 140 drafts). It never leaves a deadline blank that the gold label calls explicit for the matched drafts (0 false review flags), and it flags 31 of the 123 gold assignments that need review. Why:

- **The strict score hides what the parser read correctly.** For the two Georgia State assignment lists (32 of the 39 explicit deadlines) it pre-filled every deadline correctly (`2025-02-06T23:59` and so on), but with the whole cell as the title (`Problem set 1 – Program Evaluation`) and an empty course, while the gold label (written before the run) is title `Problem set 1`, course `Program Evaluation`. Matching on due date and title prefix (a post-hoc diagnostic, **not** the metric, and not used to change any label or rule) recovers 33 of 39 explicit deadlines. The honest reading: deadlines are read, but names and courses are not, and the table-row title rule fails on page-title suffixes.
- **Other real failure modes** (listed from the first run, not fixed): lines that start with a date (`Sept 6 — Assignment 1 Code Due ...`) keep the date in the title; a URL after the label stays in the title (`Homework #1: https://...`); a leading emoji marker stays in the title; only 12 of the 28 code-only Dickinson assignments (`PA01`, `RD02`) are drafted at all; header tables whose columns are `Due | By | Assignment` take the header word as the title; `Assignment 1: HTML.` keeps its suffix; and deadlines in prose lists inside one bullet (`Written Peer Review Due November 6, Twine project Version 2 due ...`) yield one draft per line, not per deadline.
- **Few explicit deadlines.** Only 39 of 162 gold assignments are explicit, from 4 documents, 2 of them by one author, so even a perfect parser would have its pre-filled recall decided by few layouts. Assignment recall and review-flag recall carry more weight, and they are 19.8% and 25.2%.
- **Label conventions matter.** The title and course conventions (course name when no code, no page-title suffix, `HW: warmup` kept whole) are my reading of the text, written before the run. A different reasonable reading would score higher, which is why the lenient diagnostic is reported; the headline stays the pre-registered one.

**`real_dev` and `real_heldout` together.** The same parser scores 90.7% candidate precision and 98.6% assignment recall on the development documents and 23.0% and 19.8% on the held-out ones. That gap is the measure of overfitting to `real_dev`, and the held-out number is the one to cite.

**`real_dev` details (development data).** Before any fix the extractor found 7 of 69 gold assignments and 7 of 78 drafts were real, so it fell far below the 90% target. The causes were structural, not date arithmetic: pipe, CSV and calendar rows became one giant title (or a title from the wrong cell), a lone “Due” line took the topic above it as its title, Markdown markup and a trailing “(” stayed in titles, “Daily Homework 1: Read …” kept its whole description, and `hw1` or “Midterm” were not recognised as work. After the layout fixes the split was above 90% on deadline recall (8/8), assignment recall (95.7%) and review-flag recall (95.1%) and below on candidate precision (77.6%, 19 spurious drafts of 85). The precision rules then raised candidate precision to 90.7% (68/75, 7 spurious) and assignment recall to 98.6%. Read these with three caveats.

- The 8 explicit deadlines all come from one document (UVA). Real syllabi almost never print a year beside each date, so by the policy of asking when anything is missing, 61 of 69 gold assignments must stay blank, and the extractor leaves all of them blank (0 false review flags).
- Both rounds of fixes were designed after seeing which lines failed, so these numbers are optimistic. They were never tested on unseen documents until `real_heldout`.
- The 7 remaining spurious drafts are four “Problem Set N Due” cells of the MIT 6.006 calendar (no date, so the labels do not count them, although listing them for review is arguably useful), a timed final-exam slot, a book-presentation slot and a postponed duplicate row. No general rule that did not also risk real assignments was found for them. The one missed assignment is the paraphrased “Complete the course” (CS50x names no assignment).

**Layout changes made after `real_dev`** (`intake/documents.py`, `intake/layout.py`; unit tests in `intake/tests/test_real_layouts.py`). Each is a general rule:

- Markdown emphasis, heading marks, quotes and bullets are removed before titles and course headings are read. A `#` heading with a course code after an institution prefix sets the course, and `Course: CS 377 — Name` gives the code alone.
- A title ends at the due cue, at the date, after a list number and first sentence, or at the label of “Homework 1: Read the syllabus and …” when a long description follows the colon. A trailing “is” or “on” and an open bracket are dropped. This also fixes the stress-split titles “Homework 4 is” and exam lines without a due cue.
- A pipe or tab row names its work with the cell that carries the due cue, else the first cell with an assignment noun. A row's date cell and a “due 11:59 pm” note in the same row give a deadline; prose never borrows a date like this. A table whose header has a work column and a date column (`Assessment | Due date`, `Date,Due`) lists one assignment per non-empty work cell and takes the deadline from the date cell only.
- A lone “Due” line names the work on the next line instead of the line above. A sentence that starts with “Due” and gives no date or time (“Due dates will be listed in Canvas”) no longer takes the line above as its title.
- Cancelled rows and exam review sessions are not assignments. A line with “must”, “no”, “there will” and similar policy wording, or whose assignment noun is not among its first four words, does not start a candidate unless it has a dated due cue. `hw1`, `pset2` and “Midterm” count as work.

**Precision rules added from `real_dev` only** (`intake/documents.py`; tests in `intake/tests/test_precision.py`, each written first on invented text and failing):

- A bare heading (no digit, no due cue, and no later line opening with a due cue, a date or a clock time) is not an assignment: “Final Project”, “Daily Homework”.
- A descriptive sentence with `are`, `can`, `will` or `may` before any due cue, and no date before the cue, is not drafted: “Problem sets are programming assignments”, “Entries can be revised ...”. A dated due cue in the first sentence keeps the line.
- Registrar deadlines (“add deadline”, “drop deadline”, “withdrawal deadline”) are not coursework.
- A deadline relative to a meeting (“by 1:00 PM that lab day”, “on the following lab day”) with no calendar date is a recurring rule, not one assignment.
- A size requirement (“2,000-2,500 words ...”) above a “Due” line is not the title; the line above it is.
- `Daily Homework 3: Answer the following questions.` is titled `Daily Homework 3` when a sentence of three or more words follows the colon.

Effect on earlier splits: development and held-out are unchanged at 100%. The layout fixes improved the stress split in every extraction metric and no bundle got worse (before-and-after per bundle in git history of `results.json`): deadline recall 13/18 to 15/18, dated precision 13/15 to 15/15, spurious drafts 9 to 3, page attribution 7/7 to 8/8. The precision rules left development, held-out and stress unchanged. The remaining stress failures are an assignment line absorbed by a following line with another date (two false review flags), “WebWork 12”, “Research participation credits …” and a final exam described in prose.

**Parser fixes from an intake code review** (`intake/documents.py`; tests in `intake/tests/test_parser_fixes.py`, each written first on invented text). These are general fixes, not tuned against any evaluation split, and `real_heldout` was not consulted while writing them:

- Zone abbreviations (`ET`, `EST`, `CT`, `UTC`, `GMT`, `Z`) are case-sensitive, so "5 PM et al." is no longer converted from Eastern Time. Spelled-out names (`Eastern`, `Pacific Time`) still ignore case.
- All-caps layout words ("FALL 2026", "TOTAL 100%", "ROOM", "PAGE", "WEEK", "UNIT", months and seasons) no longer set the course.
- More than 100 drafts are cut to the first 100 with a note on the first and last draft, instead of an error.
- "29 November 2026" is read. "11/29/26" is left blank with a note about the two-digit year.

Effect, measured by rerunning `python -m evaluation.intake.run` before and after: every metric of every split (development, held-out, stress, `real_dev`, `real_heldout`) is identical, and every per-bundle result is identical (`results.json` is unchanged). The `real_heldout` row therefore stays at 1/39 deadline recall, 19.8% assignment recall and 23.0% candidate precision. The fixes address defects found by reading the code and add no measured accuracy.

Calendar fixtures round-trip in every split, including the RECURRENCE-ID override across zones and the clipped DURATION event. Accuracy on documents the parser was not fitted to is now measured once, by `real_heldout`, and it is poor (see above). That split is eighteen excerpts, 39 explicit deadlines in four documents, mostly English-language courses in computing and statistics, and a single labeler (the same team that wrote the parser) wrote its gold labels; `real_dev` was adjusted after scoring and is development data. Scanned PDFs, multi-column PDF layouts and calendar exports from other systems are untested. The stress split was written by the same team that wrote the parser.

## Spanish split

`spanish` (bundles 68–79) measures the Spanish syllabus reader (`intake/language.py`, `intake/when.py` and the Spanish rules of `intake/documents.py`, `intake/weights.py` and `intake/suggest.py`; see [docs/intake.md](../../docs/intake.md#spanish-syllabi)). It uses the metrics above unchanged: deadline recall, dated-candidate precision, candidate precision, assignment recall and review-flag recall, scored before any correction.

**Protocol.** The documents and gold labels were committed first (commit `1f0eb90`, labels only, with the scorecard of the parser as it was in [results-spanish-before-fixes.json](results-spanish-before-fixes.json)); the Spanish rules were written afterwards, from the cases in the documents. Gold labels were not changed after scoring. The policy is the English one: an explicit deadline needs a year, an unambiguous reading, a clear time (`10:00` and `antes de las 9` are blank) and no named zone (`hora del este` is blank because the runner parses without a workspace zone). The one new convention is that a numeric date in a Spanish document is day-first, so `07/12/2026 a las 18:30` is labelled 2026-12-07 and `03/12/2026 a las 14:00` is 3 December.

| `spanish` | Before | After |
| --- | ---: | ---: |
| Deadline recall | 1/24 (4.2%) | 24/24 (100%) |
| Dated-candidate precision | 1/1 (100%) | 24/24 (100%) |
| Candidate precision | 2/4 (50.0%) | 35/35 (100%) |
| Assignment recall | 2/35 (5.7%) | 35/35 (100%) |
| Review-flag recall | 1/11 (9.1%) | 11/11 (100%) |
| False review flags / spurious drafts | 0 / 2 | 0 / 0 |

**These numbers are optimistic and are a regression check, not a measure of accuracy on real Spanish syllabi.** The same person wrote the documents, the labels and the rules; the rules were written from the cases the documents contain, so the final run cannot be a surprise. The documents are twelve short lines-per-assignment layouts, not real syllabi; there is no real Spanish held-out split, no PDF bundle and no scanned input, and the real splits above (English only) were not used to develop any Spanish rule. Expect real Spanish syllabi to behave like the real English ones (see the held-out result above): the dates and times are read, but titles, courses and layouts the rules have not seen will cost recall. The English splits are unchanged by this work: `summary` and `bundles` of every existing split, and the `weights` block, are identical to the committed results; the only difference in [results.json](results.json) is the new `spanish` split. The Spanish gold documents are not part of the grounded model runs below.

## Grounded model extraction

With a bring-your-own key, the parse routes can read a document with the student's model instead of the rules (`intake/assisted.py`, described in [docs/intake.md](../../docs/intake.md#grounded-model-assisted-reading-optional)). The model only points at text: every item must quote the document verbatim, its `due_text` must sit inside that quote, and the deadline is computed by the same date parser and policy as above. `--extractor llm` scores it through the same routes and metrics, adding model requests, fallbacks and the number of items dropped as ungrounded. The prompt was developed only on `development` and `real_dev`, then frozen and run once on `held-out`, `stress` and `real_heldout` with `baidu/ernie-5.5-flash-preview:free` on 2026-12-04 (0 USD). The protocol, every run and the saved provider replies, which re-score offline with `--replay`, are in [real-model/](real-model/README.md).

| Split | Reader | Deadline recall | Dated-candidate precision | Candidate precision | Assignment recall | Review-flag recall | False review flags |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `real_dev` (development data for both) | Rules | 8/8 (100%) | 8/8 (100%) | 68/75 (90.7%) | 68/69 (98.6%) | 60/61 (98.4%) | 0 |
| `real_dev` (development data for both) | Grounded model | 7/8 (87.5%) | 7/7 (100%) | 67/75 (89.3%) | 67/69 (97.1%) | 60/61 (98.4%) | 0 |
| Stress | Rules | 15/18 (83.3%) | 15/15 (100%) | 26/29 (89.7%) | 26/30 (86.7%) | 9/12 (75.0%) | 2 |
| Stress | Grounded model | 17/18 (94.4%) | 17/18 (94.4%) | 24/29 (82.8%) | 24/30 (80.0%) | 7/12 (58.3%) | 0 |
| **`real_heldout`** | Rules | 1/39 (2.6%) | 1/33 (3.0%) | 32/139 (23.0%) | 32/162 (19.8%) | 31/123 (25.2%) | 0 |
| **`real_heldout`** | **Grounded model** | **29/39 (74.4%)** | **29/30 (96.7%)** | **130/172 (75.6%)** | **130/162 (80.2%)** | **97/123 (78.9%)** | **4** |

Development and held-out score 100% with both readers. On the held-out real syllabi the grounded model raises explicit-deadline recall from 2.6% to 74.4%, assignment recall from 19.8% to 80.2% and candidate precision from 23.0% to 75.6%, still below the 90% target. A second model with the same frozen prompt, `nvidia/nemotron-3-ultra-550b-a55b:free`, run once on `real_heldout` only, reached 33/39 (84.6%) explicit deadlines, 78.4% assignment recall and 70.6% candidate precision. Its remaining misses are mostly titles and course names written differently from the labels (`warmup` for `HW: warmup`), and its 4 false review flags are one table whose time sits in its own cell, left blank for the student. It is worse than the rules on the team-written stress split's precision and review-flag recall for the same title reason. Grounding dropped 1 item in the development runs (a quote that gave Homework 8 another row's date) and none in the frozen run, and no deadline came from the model. Caveats: one model on most splits (two on `real_heldout`), one frozen run each, a free endpoint whose replies varied between runs at temperature 0, and the same single labeler.

## Grade weights

The `weights` block of [results.json](results.json) scores the grading-weights feature (`intake/weights.py`, described in [docs/intake.md](../../docs/intake.md#grade-weights-and-suggested-priority)) on [weights.json](weights.json): fourteen synthetic syllabi, each with a gold weight table and a few assignment titles labelled with the category they belong to, or `null` when the right answer is "leave it unmatched". The layouts are a Markdown table, a bullet list with a total line, an inline sentence list, a percent-first list, sentences with "worth" and "counts for", a tab table with a bare number column, a comma table, points out of a stated course total, parenthesised percents (`Midterm (20 %)`), per-assignment weights, "percent" and "per cent", and four negative cases: percents that are not weights (late penalties, grade scales, a passing mark, `100% attendance required`), a syllabus with no weights, and a category stated twice with different numbers (which must be dropped).

Extraction is scored by (category, percent) against the gold table (categories compare by case, plural and stop words). Matching asks the extracted table which category each gold title belongs to; a prediction counts as wrong when it differs from the label, including any category given to a `null` title. The block is computed offline by the rules reader and is added to the report of a rules run only (`weights_eval.py`).

| Metric | First run | Final |
| --- | ---: | ---: |
| Extraction precision | 39/39 (100%) | 41/41 (100%) |
| Extraction recall | 39/41 (95.1%) | 41/41 (100%) |
| Matching precision | 30/30 (100%) | 32/32 (100%) |
| Matching recall | 30/32 (93.8%) | 32/32 (100%) |
| Wrong matches | 0 | 0 |

The labels were written before the reader ran. The first run missed two weights, `Response Paper 1 - 10%` and `Response Paper 2 - 10%`, because the rule that rejects the end of a range (`93-100%`) also fired on a spaced hyphen. A range now needs the hyphen directly after the digit (or ` to `); `intake/tests/test_weights.py` pins both. That is the only change made after seeing a result, and it came from a plain defect, not from tuning. **These are optimistic numbers.** The fixtures are synthetic, were written by the author of the rules, and cover the layouts the rules were designed for, so the score is a regression check and not a measure of accuracy on real syllabi; the real `real_dev` and `real_heldout` excerpts were not used and have no weight labels. No existing metric changed: the `summary` and `bundles` sections of `results.json` are byte-identical to the committed ones, and the only difference is the new `weights` key. The real-model results above predate the `weights` request (a paragraph appended after the fenced document; the frozen system prompt and its hash are unchanged) and were not rerun.

[Per-bundle and per-split results](results.json)
