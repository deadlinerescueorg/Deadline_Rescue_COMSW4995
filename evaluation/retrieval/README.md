# Retrieval evaluation

Does the chat agent's keyword retrieval find the right items when students
phrase things differently? The answer decides whether semantic (embedding)
search is worth adding. It was first run as measurement only (the baseline
rows below), then used to guide the keyword-retrieval changes in
`intake/lexical.py`.

```sh
python -m evaluation.retrieval --output /tmp/retrieval.json
diff -u evaluation/retrieval/results.json /tmp/retrieval.json   # only latency differs
```

## What is measured

- **Fixtures** ([fixtures.json](fixtures.json), loaded by [fixtures.py](fixtures.py)):
  five invented students with 10 to 16 assignments each (68 in total) across two
  to four courses, each with a title, course and source excerpt, plus two or
  three saved decisions. They include near-duplicates ("Problem Set 3" and
  "Problem Set 4", "Lab Report 3" and "Lab Report 4") and the same title in
  different courses ("Midterm Exam"). Assignments go in through the real
  `POST /api/intake/confirm`; decisions through `AgentStore.add_decision`. Both
  use temporary databases.
- **Queries** ([queries.py](queries.py)): 74 queries with gold ids, tagged by type.
  **All queries and labels were committed before retrieval was first run on
  them** (commit `test(evaluation): add retrieval fixtures and labeled queries
  before any run`), and none was edited afterwards. A label says what the
  student means, not what the search returns.
- **Surfaces.** Task queries call `intake.api.search_tasks` with the raw text, as
  the `search_memory` tool does (top 5 kept). Decision queries call
  `AgentStore.search_decisions` with the raw message, as `agent/loop.py` does
  every turn. One negative query is sent to the decision search.
- **Metrics.** `recall@k` is the fraction of a query's gold ids in the top k, so a
  query with three gold ids (every "stats homework") cannot exceed 0.33 at
  `recall@1`. MRR uses the first gold id. The false-positive rate is the share
  of negative queries that returned anything in the top 5. Recall and MRR
  average over queries with gold ids; latency is in milliseconds per call
  (machine dependent, ignored by the CI comparison).

## Tune and check halves (guard against overfitting)

The 74 queries are the only labelled set, so tuning on all of them would
overstate the result. `split_of` in [run.py](run.py) assigns each query to the
`tune` or `check` half by the parity of the first byte of `sha256(query id)`,
deterministically and before any retrieval change. Every design choice (which
steps to take, the stopword list, the 50 percent coverage floor, bm25 column
weights, the alias table, the one-edit typo rule) was made by looking at the
`tune` half (43 queries). The `check` half (31 queries) was only measured, at
every step, and **the check half is the honest number**. Both halves are small
(`course_only` has 2 check queries, `typo` 3), so differences of one query move
a type by 0.17 to 0.50. `results.json` carries `by_split` and `by_split_type`.

Caveat: all 74 queries were written by one author who also wrote the fixtures,
and I saw all failures before choosing aliases, so the split limits but does not
remove leakage. In particular the alias table is general student vocabulary
(see `ALIASES` in `intake/lexical.py`, each entry justified there), and the
`bst` and `dm` shorthands from the queries were deliberately left out.

## Results

Current numbers after the five retrieval steps below. Baseline is in the
before/after table.

| Type | Queries | recall@1 | recall@5 | MRR | False positives | Mean ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `exact` | 13 | 0.92 | 1.00 | 1.00 | n/a | 2.81 |
| `paraphrase` | 13 | 1.00 | 1.00 | 1.00 | n/a | 3.69 |
| `course_only` | 8 | 0.40 | 1.00 | 0.92 | n/a | 4.07 |
| `typo` | 10 | 1.00 | 1.00 | 1.00 | n/a | 3.57 |
| `abbreviation` | 13 | 0.92 | 1.00 | 0.94 | n/a | 2.36 |
| `decision` | 11 | 0.64 | 0.64 | 0.64 | n/a | 2.12 |
| `negative` | 6 | n/a | n/a | n/a | 0.00 | 1.33 |
| **all** | 74 | 0.84 | 0.94 | 0.92 | 0.00 | 2.90 |

Per-query returns are in [results.json](results.json).

## What changed, step by step (recall@5)

Each row adds one change on top of the previous ones and was re-measured.
"FP" is the false-positive rate on the negative queries (3 per half).

Tune half:

| Step | exact | paraphrase | course_only | typo | abbreviation | decision | all | FP |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline | 1.00 | 0.43 | 0.00 | 0.00 | 0.00 | 0.60 | 0.35 | 0.00 |
| 1. index course name | 1.00 | 0.43 | 0.17 | 0.00 | 0.00 | 0.60 | 0.38 | 0.00 |
| 2. OR + bm25 + floor | 1.00 | 0.86 | 0.83 | 1.00 | 0.71 | 0.60 | 0.85 | 0.00 |
| 3. porter stemming | 1.00 | 1.00 | 0.83 | 1.00 | 0.86 | 0.80 | 0.93 | 0.00 |
| 4. aliases | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.80 | 0.97 | 0.00 |
| 5. typo correction | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.80 | 0.97 | 0.00 |

Check half (the honest number):

| Step | exact | paraphrase | course_only | typo | abbreviation | decision | all | FP |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.67 | 0.32 | 0.00 |
| 1. index course name | 1.00 | 0.00 | 0.00 | 0.00 | 0.17 | 0.67 | 0.36 | 0.00 |
| 2. OR + bm25 + floor | 1.00 | 0.83 | 1.00 | 1.00 | 0.83 | 0.33 | 0.79 | 0.00 |
| 3. porter stemming | 1.00 | 1.00 | 1.00 | 1.00 | 0.83 | 0.50 | 0.86 | 0.00 |
| 4. aliases | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.50 | 0.89 | 0.00 |
| 5. typo correction | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.50 | 0.89 | 0.00 |

Reading the steps:

1. **Course name** is a fourth indexed column (title, course, excerpt). On its
   own it helps only queries that already matched every word.
2. **OR with bm25.** A record matches when it contains at least half of the
   query's content words (rounded up; filler words such as "the", "my" and
   "about" are dropped first), ranked by `bm25` with title weighted 3, course 2
   and excerpt 1. This is the large gain and it is also where precision is at
   risk: the floor is what keeps negatives empty. Unit tests pin that
   "tax return deadline", "organic chemistry" and one-word-in-four queries
   return nothing. The decision search now uses the same engine (it used
   to OR every word with no floor), and its check half fell from 0.67 to
   0.33 then recovered to 0.50: filler words used to match by accident.
3. **Porter stemming** (`tokenize='porter unicode61'`). There is no stored FTS
   table to migrate: both searches load the owner's rows into a throwaway `temp`
   table on every call, so the tokenizer simply applies from the next search and
   no schema version changed.
4. **Aliases**: a short table of student shorthand (pset, hw, os, db, calc,
   stats, econ, chem, hist, soc, psych, acct, bio, phys, cs, proj, prof, prelab),
   each justified in a comment. Aliases only add alternatives; the typed word is
   always searched too, and `hw2` also searches "homework 2".
5. **Typo correction**, kept because it did not cost precision: a query word of
   five or more letters that matches nothing is compared with the words in this
   owner's own rows and replaced by those with the same first letter that are
   exactly one edit away (substitution, insertion, deletion or adjacent swap). It
   never touches a word that already matches. It raised typo recall@1 on the
   tune half from 0.71 to 1.00 (recall@5 was already 1.00 at step 2, because the
   other words in the query matched and the top five were enough in these small
   workspaces) with no false positives.

**Read recall@5 with care.** Student workspaces here have 10 to 16 items, so top
five covers a third of the workspace and OR-matching returns the gold item
whenever any query word hits it. `recall@1` and MRR are stricter. On the check
half, MRR went from 0.00 to 1.00 for paraphrase, course-only, typo and
abbreviation; `course_only` recall@1 is 0.40 because those queries have three
gold items ("my stats homework") and cannot exceed 0.33 per item at rank 1.

Before and after, per type and half (recall@5; MRR for the check half):

| Type | Tune n | Tune recall@5 | Check n | Check recall@5 | Check MRR |
| --- | ---: | ---: | ---: | ---: | ---: |
| `exact` | 8 | 1.00 to 1.00 | 5 | 1.00 to 1.00 | 1.00 to 1.00 |
| `paraphrase` | 7 | 0.43 to 1.00 | 6 | 0.00 to 1.00 | 0.00 to 1.00 |
| `course_only` | 6 | 0.00 to 1.00 | 2 | 0.00 to 1.00 | 0.00 to 1.00 |
| `typo` | 7 | 0.00 to 1.00 | 3 | 0.00 to 1.00 | 0.00 to 1.00 |
| `abbreviation` | 7 | 0.00 to 1.00 | 6 | 0.00 to 1.00 | 0.00 to 1.00 |
| `decision` | 5 | 0.60 to 0.80 | 6 | 0.67 to 0.50 | 0.67 to 0.50 |
| **all positive** | 40 | 0.35 to 0.97 | 28 | 0.32 to 0.89 | 0.32 to 0.89 |
| `negative` (false positives) | 3 | 0.00 to 0.00 | 3 | 0.00 to 0.00 | n/a |

Latency: 1 to 4 ms mean per search call on the evaluation workspaces, p95 under
11 ms (machine dependent and ignored by the CI comparison; the baseline run on
the same machine was 1 to 4 ms). The cost is building the owner's temporary
index per call (unchanged), plus a few extra FTS probes per query word and, only
when a word matches nothing, a scan of the owner's own vocabulary.

Searches are still scoped to the owner: only the caller's rows are loaded into
the temporary table (a test seeds a second student and checks nothing crosses),
query text never enters the FTS query language (words are quoted phrases), and
`search_memory` results still reach the model fenced as untrusted (`agent/tools.py`
is unchanged).

## Conclusion

Most of the original failures were lexical, as the baseline analysis guessed.
Four of five cheap fixes moved the check half from 0.32 to 0.89 recall@5 with
no false positives on the six negatives (3 per half; a small sample, so this
shows no failure rather than a low rate). What still fails, all in the `decision`
type, is genuinely semantic:

- "how long should work sessions be" (decision says "90 minute blocks")
- "late night restrictions" ("cannot work between 9 PM and midnight")
- "how long can I study at night" ("three hours of study per weekday evening")
- "when should I finish SONA credits" ("Research participation hours ...")

Most share no word at all with the saved decision; "study at night" shares only
"study", which is too little coverage (one of three words) under the floor.
Either way, no alias or one-edit spelling links the rest, so keyword retrieval
as built does not find them and the result is an empty list. Also still weak: the
aliases cover only the common shorthand and will miss a nickname the table does
not list, typos of two edits or in the first letter are not corrected, and
`course_only` queries return all of a course's items plus weaker partial
matches.

Are embeddings still warranted? Yes, but for a much smaller problem than the
baseline suggested: true paraphrases of decisions (4 of 11 decision queries
fail, 3 of 6 on the check half) and synonyms in general ("balanced tree
implementation" for "Binary Search Trees" passes today only because the other
words "implementation" and "tree" hit the excerpt). Task retrieval is now at
the ceiling of this labelled set, so the evidence for embeddings on assignments
is weak; the evidence for them on the decision log is real. If added, blend
them with the keyword leg rather than replace it (exact titles and
"Problem Set 3" versus "4" are a keyword strength). A larger labelled set,
especially more negatives, should come first, because 3 negatives per half
cannot detect a 10 percent false-positive rate.

## Limits

Small, hand-written, and the labels reflect one author's idea of what students
say; 74 queries over 5 workspaces gives wide error bars per type (6 to 13 queries
each) and only 6 negatives. The fixtures are far smaller than a real semester.
Task and decision searches now share one OR engine with a floor, but the one
decision negative still shares no word with any saved decision, so decision
precision is barely tested.
