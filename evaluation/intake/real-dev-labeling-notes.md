# Real split: source selection and labeling notes

These notes were written while the `real_dev` split (bundles 35-49) was assembled, **before the extractor was run on any of it**. The labels in [bundles.json](bundles.json) were committed first. Nothing here was adjusted after seeing parser output.

## Selection

Only text with an explicit open license on the page or in the repository was used, and only deadline-relevant excerpts were kept. Every bundle carries a `source` block (title, URL, license, attribution, retrieval date, document kind and a `changes` note that lists every transformation). Sources were retrieved on 2026-12-02. A script confirmed that each excerpt line occurs in the retrieved source text (ignoring case, whitespace and punctuation). Four bundles (SI 666, the UIC schedule and syllabus, and the 6.006 table) skip the automatic check because a CSV or HTML table was re-rendered or a page-number line was removed (`changes` says so); I compared those by eye.

Considered and rejected for licensing: Berkeley CS 61A, CS 162, CS 186, CS 188 and Data 8, Stanford CS 336, CMU 15-445, CS50 Extension CSCI E-33a (no license statement on the page, even though it has ISO 8601 deadlines with offsets). Two CUNY zero-textbook-cost syllabi and an Idaho Pressbooks syllabus could not be retrieved, so they were not used. MIT OpenCourseWare pages state CC BY-NC-SA 4.0 and are used as precision checks because they give "Session N" or "Day N" rather than dates.

Real syllabi rarely state a year next to each date, so few real deadlines are explicit under the system policy.

## Gold-label conventions

The fields `title`, `course`, `due` and `excerpt` follow the existing format. A task has a non-empty `due` only when the text fixes year, date and a local clock time, with no named zone. That is the same policy as the other splits. Four extra fields record what the text says, independently of that policy:

- `stated`: the date and time as written, copied from the excerpt.
- `zone`: a zone named in the text ("UTC"), otherwise empty.
- `review_reason`: why `due` is empty (`no year`, `no time`, `no year; no time`, `named zone`).
- `title_note`: set when the title is my wording because the text names no assignment.

The runner does not score `stated`, `zone` or `review_reason` (they are stripped before the task round trip). No excerpt states an effort estimate for a specific assignment, so no gold task has an estimate and effort is unscored.

Decisions made during labeling:

- A year in a course heading ("Fall 2018", "2024W1", "(Fall 2024)") does not supply the year of a date. Those deadlines get `due: ""` with `review_reason: no year`. This keeps the conservative "ask when ambiguous" policy and is the largest single reason the explicit count is small.
- Exams with dates count as assignments needing review when they lack a time (same as the stress split). Review sessions, lectures, labs, "add/drop deadline" rows, cancelled meetings and student presentation slots are not assignments.
- An assignment mentioned twice (CS50x repeats one completion deadline; Connect Four is postponed and then due) is one gold task. Postponed entries are not gold.
- The UBC `hw5` and `hw6` rows strike through the old date; the gold `stated` is the revised date.
- CS50x gives a course-completion deadline in ISO 8601 with a `+00:00` offset and names no assignment. I labeled it as one task titled "Complete the course", with `zone: UTC` and `due: ""` because the runner parses without a workspace zone. Its title is unavoidably my paraphrase.
- UVA CS 2130 states the due time in the row's notes cell and the date in the row's date cell. Reading the two together is a labeling judgment: I count Homework 1 to 8 as explicit (date, year and `11:59 pm` all appear in the row).
- UIC CS 377 lists deadlines by class date with no time of day; each is `no time`. "Online account scrap doll; Iron Giant reflection" is two gold tasks.
- Markdown sources keep their raw markup (`#`, `**`, table pipes); `changes` notes where link columns were dropped.
- Calendars are paired round-robin with the existing fixtures. They exercise the round trip only and do not affect extraction scores.

## Precision-check documents (no gold tasks)

Bundles 44-49 have zero gold tasks. Any draft they produce is spurious: MIT 6.1810, 18.S191, 3.020, 7.003 and 6.006 give deadlines only as rules ("11:59:59 PM on the day that the lab is due", "Problem Set 0 Due" in a session table) and the UIC syllabus sends dates to Canvas.

## Counts at commit time

15 bundles, 69 gold tasks: 8 explicit under the policy (UVA Homework 1 to 8) and 61 that need review. Nine bundles contain assignments and six are precision checks.
