# Real held-out split: source selection and labeling notes

These notes were written and committed together with the gold labels (bundles 50-67 in [bundles.json](bundles.json)) **before the extractor was run on any of the text**. The parser was not changed in response to the first held-out run.

## Selection

Eighteen excerpts from sources that were not used for the `real_dev` split. Every bundle's `source` block records the title, URL, license, the evidence for the license (the footer or repository `LICENSE` text), attribution, retrieval date and a `changes` note listing every transformation. Sources were retrieved on 2026-12-02. Only lines that carry deadlines (plus the heading that names the course) were kept, verbatim; tables were rendered one row per line with cells joined by ` | `, and the Georgia State assignment lists were assembled one line per assignment page (see `changes`). Licenses: CC BY 4.0, CC BY-SA 4.0 (and the 4.0 United States version), CC BY-NC 4.0 and CC BY-NC-SA 4.0.

Rejected for licensing or other reasons by the collection agents (not used): Scottsdale CC BUS 305 (the license covers the textbook credit, not the syllabus), McLennan GEOL 1404 and UMD CMSC 456 (no license), JMU CS 374 (due dates on separate pages), Cornell Physics 2207 and Berkeley Stat 156 (license but no deadlines), MIT circuits.mit.edu (license covers images only), UF AEB 2014, ACC Learning Framework and TAMUC 82547 (license covers the textbook only), Western PolSci 3210F (license covers only an AI-policy section), UofT INF2177 (conflicting license labels), UT INF385T, Duke STA, CMU 11-785 and Duke IDS 702 (no license or no usable deadlines), CMU datasciencecourse.net 2025 and cse232-msu (no license or license "Other"), CUNY Academic Commons, CUNY Academic Works, Univ. of Montana and Stony Brook pages (blocked to automated fetching), worldmaking/digm5010 (MIT software license, not a CC license), and the 2025 Georgia Tech PHYS 3209 repository (CC BY 4.0, but no dated deadlines). Princeton COS 418 (CC BY-NC-SA 3.0 stated only for "lectures and related materials") and a YAML homework list from ECE 2250 were collected but not used, because the license scope was unclear and the date order of its numeric dates is ambiguous.

Several Georgia State sources by the same author (Andrew Heiss) were available; only the two assignment lists with full dates and times are in the split, so two bundles share an author and an institution.

## Counts

18 bundles, 162 gold assignments. **Only 39 deadlines are explicit under the system policy, and they come from 4 documents** (the two Georgia State assignment lists, 32 together, SOCI 3040 with 4 and CS 475 KIIS with 3). The target of 30 explicit deadlines across at least 8 documents was met for the count but not for the number of documents: after two collection rounds, the openly licensed documents that state a year and a clock time on the same line were almost all by one author. Most licensed course pages give deadlines with a time but no year, or a year but no time. The rest of the gold assignments (123) need review. Two bundles (the MIT HST.953 calendar and the Tufts digital humanities syllabus) have no gold assignment: they give deadlines only as week numbers or rules, so every draft from them is spurious.

## Gold-label conventions

Same as [real_dev](real-dev-labeling-notes.md): a non-empty `due` only when the text fixes year, date, an unambiguous date order and a local clock time with no named zone. The extra fields `stated`, `zone`, `review_reason` and `title_note` record what the text says and are not scored.

Decisions made while labeling (all before the extractor ran):

- A year in a heading or on a nearby line does not supply the year of a date (Utah, Pacific-time and one-year-heading documents): `no year`.
- A time given once in a general sentence ("Homeworks are due at 11:59pm Eastern Time", UBC "Deadlines are all by 11:59 pm (Pacific time)") does not give the line a time, and a named zone makes the deadline need review. UVA CS 3130 Homework "OOO" states `due 10:45am` on its line, but the Eastern zone of the sentence above applies, so it is labeled `named zone`.
- "one minute before midnight" and "by midnight" are not clock times (same as `midnight` in the stress split): `no clock time`.
- Dates like `9/8`, `09/03/26` and `10.15.25` are not unambiguous in order or year: review.
- Course is the course code written in the source (`SOCI 3040`, `CS 475`, `COMP 491`, `50:989:312`); where there is none, the course name (`Program Evaluation`, `Data Visualization with R`, `Applied Computational Genomics`).
- Titles drop the due phrase and the course-name suffix of the Georgia State page titles ("Problem set 1 – Program Evaluation" is titled `Problem set 1`). `Assignment 1: HTML.` is titled `Assignment 1`. Titles that repeat words in the source are kept as written (York `Assignment 2 Milestone 1 Milestone 1 Code`).
- Dickinson COMP 491 lists work as codes (PA01, RD01, ER01, PE01 ...) in a Due column; each code is one gold task titled with the code, dated by its row. A `(Mon. noon)` code is due on the Monday before the row date, which is not stated. This one document contributes 28 of the 162 gold tasks. It originally had 33; the confirm route accepts at most 30 tasks, which stopped the first evaluation attempt in the round-trip replay (before any extraction score was read), so its last two rows (12/08 and 12/16) were dropped from the excerpt and the labels, recorded in the bundle's `changes`.
- Not gold: lectures, labs, class sessions, group-presentation slots (Pomona), activities (UC Davis A 1 and A 2, "Proposal"), the dateless `TBA` final exam (SOCI 3040), the "all homework is due at 8 am on the next class" and "Homework will be due on Wednesdays" rules, and the repeated "Post five Mastodon engagements".
- Dated in-class quizzes and exams are gold, as in `real_dev`. Pomona's one line of six quiz dates is one task, `Check-in quizzes`.
- The UVA CS 3710 text says the final is on `December 15, 2024` for a fall 2025 course (a source typo kept verbatim); the final is labeled `Final` with `due: ""` because the text gives a time range and the year conflicts with the term.
- Calendars are paired round-robin with the existing fixtures and affect only the round trip.
