"""Shared keyword retrieval over a temporary SQLite FTS5 table.

Both ``intake.api.search_tasks`` (assignments) and
``agent.memory.AgentStore.search_decisions`` (decisions) load one owner's rows
into a throwaway ``temp`` FTS5 table and call :func:`ranked_rowids`. Nothing
here is persisted, so there is no stored index to migrate: the table definition
in :data:`TOKENIZER` applies the next time a search runs.

How a query is matched:

1. The text is cut into lowercase words (runs of word characters, a linear
   scan; student text never reaches inside the FTS query language) and filler words in
   :data:`STOPWORDS` are dropped.
2. Every remaining word becomes a *term*. A record matches the query when at
   least half of the terms (rounded up) appear in it. This is the relevance
   floor: it makes the search forgiving of one stray word but keeps a query
   such as "tax return deadline" from returning a record that merely contains
   "deadline".
3. Matching records are ordered by FTS5 ``bm25`` (rarer words and more
   matches rank higher; column weights favour titles).
"""

import math
import re
import sqlite3
from collections.abc import Sequence

# FTS5 tokenizer for the temporary tables.
TOKENIZER = "porter unicode61"
# Longest query considered, and most terms kept from it.
MAX_QUERY_CHARS = 200
MAX_TERMS = 12
# Share of terms a record must contain, as a fraction (rounded up).
MIN_COVERAGE = 0.5
# Common English filler that carries no meaning for retrieval. Kept short and
# generic: question words, articles, prepositions, pronouns and light verbs.
STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "on",
        "in",
        "at",
        "to",
        "for",
        "from",
        "by",
        "with",
        "about",
        "into",
        "over",
        "my",
        "me",
        "i",
        "we",
        "our",
        "your",
        "you",
        "it",
        "its",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "am",
        "do",
        "does",
        "did",
        "can",
        "could",
        "should",
        "would",
        "will",
        "what",
        "when",
        "where",
        "which",
        "who",
        "how",
        "why",
        "that",
        "this",
        "these",
        "those",
        "there",
        "than",
        "then",
        "so",
        "if",
        "as",
        "not",
        "no",
        "please",
        "any",
        "some",
    }
)
WORD = re.compile(r"\w+")


def terms(query: str) -> list[str]:
    """Return the distinct content words of ``query``, lowercased, in order."""
    words = WORD.findall(query[:MAX_QUERY_CHARS].lower())
    kept = [w for w in dict.fromkeys(words) if w not in STOPWORDS]
    return kept[:MAX_TERMS]


def _match(words: Sequence[str]) -> str:
    """Build an FTS5 query OR-ing each word as a quoted phrase."""
    return " OR ".join(f'"{word}"' for word in words)


def ranked_rowids(
    db: sqlite3.Connection,
    query: str,
    weights: Sequence[float],
    limit: int | None = None,
) -> list[int]:
    """Return rowids of the ``lookup`` table matching ``query``, best first.

    ``lookup`` must be a ``temp`` FTS5 table created with :data:`TOKENIZER`
    that already holds only the caller's own rows. ``weights`` is the ``bm25``
    weight per column, with ``0`` for UNINDEXED ones. Ties keep rowid order, so
    results are stable.
    """
    words = terms(query)
    if not words:
        return []
    seen: dict[int, int] = {}
    for word in words:
        for (rowid,) in db.execute(
            "SELECT rowid FROM lookup WHERE lookup MATCH ?", (_match([word]),)
        ):
            seen[rowid] = seen.get(rowid, 0) + 1
    need = max(1, math.ceil(MIN_COVERAGE * len(words)))
    # FTS5 lets a table choose its ranking function; ``rank`` then orders by it.
    db.execute(
        "INSERT INTO lookup(lookup, rank) VALUES('rank', ?)",
        (f"bm25({','.join(str(float(w)) for w in weights)})",),
    )
    ranked = db.execute(
        "SELECT rowid FROM lookup WHERE lookup MATCH ? ORDER BY rank, rowid",
        (_match(words),),
    )
    found = [rowid for (rowid,) in ranked if seen.get(rowid, 0) >= need]
    return found if limit is None else found[:limit]
