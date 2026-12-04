# Retrieval evaluation

Does the chat agent's keyword retrieval find the right items when students
phrase things differently? The answer decides whether semantic (embedding)
search is worth adding. This is measurement only: no retrieval code changed.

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

## Results

| Type | Queries | recall@1 | recall@5 | MRR | False positives | Mean ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `exact` | 13 | 0.92 | 1.00 | 1.00 | n/a | 0.78 |
| `paraphrase` | 13 | 0.23 | 0.23 | 0.23 | n/a | 0.63 |
| `course_only` | 8 | 0.00 | 0.00 | 0.00 | n/a | 0.63 |
| `typo` | 10 | 0.00 | 0.00 | 0.00 | n/a | 0.61 |
| `abbreviation` | 13 | 0.00 | 0.00 | 0.00 | n/a | 0.58 |
| `decision` | 11 | 0.64 | 0.64 | 0.64 | n/a | 0.55 |
| `negative` | 6 | n/a | n/a | n/a | 0.00 | 0.60 |
| **all** | 74 | 0.32 | 0.34 | 0.34 | 0.00 | 0.63 |

Per-query returns are in [results.json](results.json).

## Conclusion

Keyword search is reliable only when the student uses the title's own words
(`exact`: recall@5 1.00). Everything else mostly fails
silently: paraphrases 0.23, course-only requests,
typos and abbreviations all 0.00, and decision lookups 0.64. The six negative queries
returned nothing, so no false positives; most failures are likewise empty
results. A few positive queries do return a wrong record ("how long should work
sessions be" returns the Friday-job decision), so the search does not fail
purely closed. When it finds nothing the model gets an empty list and must fall
back to the full workspace listing.

Where it fails, and why:

- **Every word must match (`search_tasks` joins words with AND).** One filler
  word ("the", "my", "about") that is absent from the title and excerpt returns
  nothing. This alone sinks many paraphrases.
- **No stemming.** "indexes" does not match "indexing", "sets" does not match
  "Set", and "poll" does not match "polls".
- **Course names are not indexed.** `course_only` queries ("my stats homework")
  search only title and excerpt, so they return nothing unless the model passes
  the `course` filter.
- **No fuzziness.** Typos, abbreviations ("pset", "HW2", "OS", "DM", "acct") and
  aliases ("SONA", "WWI") are different tokens.
- **Decisions use OR**, so they never return nothing for a message that shares a
  common word, but ranking is by rare words only: "how long should work
  sessions be" returned the wrong decision, and synonyms ("late night" for
  "9 PM and midnight") miss.

Does this justify hybrid semantic search? Yes, with an ordering. Most failures
here are lexical, not semantic, and cheap fixes should be tried first and
re-measured with this harness: drop stopwords or fall back from AND to OR,
add a Porter stemmer or prefix matching, index the course name, and add a small
alias table (pset, HW, OS). Typos need trigram or edit-distance matching. What
none of those can fix is a true paraphrase with no shared word ("balanced tree
implementation" for "Binary Search Trees", "psych" for "Intro Psychology"
beyond an alias), and for those embeddings blended with FTS5 (hybrid) are
warranted. Keep the keyword leg: exact titles already score
1.00 and embeddings are weaker on near-duplicate titles ("Problem Set 3"
versus "4").

## Limits

Small, hand-written, and the labels reflect one author's idea of what students
say; 74 queries over 5 workspaces gives wide error bars per type (6 to 13 queries
each) and only 6 negatives. The fixtures are far smaller than a real semester.
The decision negative query shares no word with any saved decision; a
common-word negative could return a false positive because decision
search ORs its words.
