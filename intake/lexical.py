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
# Query words shorter than this are never spell-corrected: one edit changes
# too large a share of a short word, so near-misses are usually other words.
MIN_FUZZY_CHARS = 5
# Most near-miss spellings tried for one query word.
MAX_CORRECTIONS = 3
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
# Letters and digits only: the unicode61 tokenizer splits at underscores, so the
# query and the typo vocabulary must too.
WORD = re.compile(r"[^\W_]+")
# A letters-then-digits token such as "hw2" or "ps3". Two disjoint character
# classes, so matching is linear.
LETTERS_DIGITS = re.compile(r"([^\W\d_]+)(\d+)")
# Student shorthand and the words it stands for, applied to whole query tokens
# token is always searched too. Each entry is something students write that no
# stemmer can recover, with one meaning in nearly every academic context:
#   pset, psets, ps  -> problem set(s): "Problem Set 3" is the usual title.
#   hw               -> homework.
#   os               -> operating systems: a very common course name.
#   db, dbs          -> databases.
#   calc             -> calculus; stats -> statistics; econ -> economics;
#   chem -> chemistry; hist -> history; soc -> sociology; psych -> psychology;
#   acct -> accounting; bio -> biology; phys -> physics: department nicknames.
#   cs               -> computer science.
#   proj             -> project; prof -> professor.
#   prelab           -> "pre lab": the tokenizer splits "Pre-lab" at the hyphen.
ALIASES: dict[str, tuple[str, ...]] = {
    "pset": ("problem set",),
    "psets": ("problem sets",),
    "ps": ("problem set",),
    "hw": ("homework",),
    "os": ("operating systems",),
    "db": ("databases",),
    "dbs": ("databases",),
    "calc": ("calculus",),
    "stats": ("statistics",),
    "econ": ("economics",),
    "chem": ("chemistry",),
    "hist": ("history",),
    "soc": ("sociology",),
    "psych": ("psychology",),
    "acct": ("accounting",),
    "bio": ("biology",),
    "phys": ("physics",),
    "cs": ("computer science",),
    "proj": ("project",),
    "prof": ("professor",),
    "prelab": ("pre lab",),
}


# Columbia course codes carry a section letter between the department and the
# four-digit number: "COMS W4995", "COMS E6998", "STAT UN1201", "COMS BC3159".
# Students drop it ("COMS 4995"), so both spellings must match. The infix is
# only recognised directly before exactly four digits (plus an optional
# letter suffix), so "CS 101" never matches "MCS 1010": whole codes are
# compared, never substrings.
SECTION_INFIXES = ("w", "e", "g", "gu", "gr", "bc", "un", "q", "s", "v", "f")
# Longest first so "gu" is read as one infix, not "g" and a stray "u".
_INFIX = "|".join(sorted(SECTION_INFIXES, key=len, reverse=True))
_NON_ALNUM = re.compile(r"[\W_]+")
# Department letters, optional infix, number. A department is any run of
# letters when a space follows it ("ECE W4995") but exactly four letters when
# the code is run together ("COMSW4995"), so "BIOE 4000" or "BIOE4000" is never
# misread as department "BIO" with infix "E". Both forms are linear to match.
_SPACED_CODE = re.compile(
    rf"([a-z]{{2,}}) (?:(?:{_INFIX}) ?)?(\d{{4}}[a-z]?)(?![a-z\d])"
)
_JOINED_CODE = re.compile(rf"([a-z]{{4}})(?:{_INFIX})?(\d{{4}}[a-z]?)(?![a-z\d])")
_NUMBER = re.compile(r"\d{4}")
_INFIXED = re.compile(rf"(?:{_INFIX})(\d{{4}})")


def course_code(course: str) -> str | None:
    """Return the department-and-number part of a course, or ``None``.

    Case, spacing, punctuation and a section infix directly before the
    four-digit number are ignored: ``"COMS W4995 Applied ML"``,
    ``"COMSW4995"`` and ``"coms 4995"`` all give ``"coms4995"``. A title
    after the code is not part of it. ``None`` when the text does not start
    with a code.
    """
    text = _NON_ALNUM.sub(" ", course.casefold()).strip()
    for pattern in (_SPACED_CODE, _JOINED_CODE):
        found = pattern.match(text)
        if found:
            return found.group(1) + found.group(2)
    return None


def course_key(course: str) -> str:
    """Return a comparison key for a course name or code.

    The code (see :func:`course_code`) when there is one, otherwise the whole
    name with case, spacing and punctuation ignored.
    """
    return course_code(course) or _NON_ALNUM.sub("", course.casefold())


def same_course(wanted: str, course: str) -> bool:
    """Report whether ``course`` is the course ``wanted`` (empty matches all).

    Two courses that both start with a code are compared on the code alone, so
    ``"COMS 4995"`` is ``"COMS W4995 Applied ML"``. Otherwise whole keys are
    compared. Never substrings: ``"CS 101"`` does not match ``"MCS 1010"``,
    nor ``"BIOE 4000"`` ``"BIO 4000"``.
    """
    key = course_key(wanted)
    return not key or key == course_key(course)


def _alternatives(word: str) -> tuple[str, ...]:
    """Return every phrase that counts as a match for one query word.

    The word itself always comes first; aliases add phrases. A token like
    ``hw2`` also gets ``homework 2``, while ``w4118`` (not an alias) is left
    alone so course codes keep matching whole.
    """
    found = [word, *ALIASES.get(word, ())]
    if _NUMBER.fullmatch(word):
        found += [f"{infix}{word}" for infix in SECTION_INFIXES]
    elif infixed := _INFIXED.fullmatch(word):
        found.append(infixed.group(1))
    split = LETTERS_DIGITS.fullmatch(word)
    if split and split.group(1) in ALIASES:
        found += [f"{alias} {split.group(2)}" for alias in ALIASES[split.group(1)]]
    return tuple(found)


def within_one_edit(a: str, b: str) -> bool:
    """Report whether ``a`` and ``b`` differ by exactly one edit.

    The edits are inserting, deleting or substituting one character, or
    swapping two adjacent ones (the common typing slip). Linear time.
    """
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        if a[i + 1 :] == b[i + 1 :]:
            return True  # one substitution
        return a[i] == b[i + 1] and a[i + 1] == b[i] and a[i + 2 :] == b[i + 2 :]
    longer, shorter = (a, b) if len(a) > len(b) else (b, a)
    return longer[i + 1 :] == shorter[i:]  # one insertion or deletion


def terms(query: str) -> list[tuple[str, ...]]:
    """Return one group of alternative phrases per content word in ``query``.

    Words are lowercased and distinct; filler words are dropped. A record
    covers a term when it contains any phrase in the term's group.
    """
    words = WORD.findall(query[:MAX_QUERY_CHARS].lower())
    kept = [w for w in dict.fromkeys(words) if w not in STOPWORDS]
    return [_alternatives(w) for w in kept[:MAX_TERMS]]


def _match(phrases: Sequence[str]) -> str:
    """Build an FTS5 query OR-ing each phrase, quoted as a literal phrase."""
    return " OR ".join(f'"{phrase}"' for phrase in phrases)


def _hits(db: sqlite3.Connection, group: Sequence[str]) -> set[int]:
    """Return the rowids of ``lookup`` containing any phrase of ``group``."""
    rows = db.execute("SELECT rowid FROM lookup WHERE lookup MATCH ?", (_match(group),))
    return {rowid for (rowid,) in rows}


def _vocabulary(db: sqlite3.Connection) -> set[str]:
    """Return the distinct lowercase words in every text column of ``lookup``."""
    words: set[str] = set()
    for row in db.execute("SELECT * FROM lookup"):
        for value in row:
            if isinstance(value, str):
                words.update(WORD.findall(value.lower()))
    return words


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

    A query word that matches nothing exactly is spell-corrected against the
    words of this owner's own rows: only when it has at least
    :data:`MIN_FUZZY_CHARS` letters, and only to words with the same first
    letter that are exactly one edit away (see :func:`within_one_edit`). Words
    that already match are never altered, so correction cannot dilute a
    correct query.
    """
    groups = terms(query)
    if not groups:
        return []
    hits = [_hits(db, group) for group in groups]
    vocabulary: set[str] | None = None
    for i, group in enumerate(groups):
        word = group[0]
        if hits[i] or len(word) < MIN_FUZZY_CHARS:
            continue
        vocabulary = _vocabulary(db) if vocabulary is None else vocabulary
        near = sorted(
            w for w in vocabulary if w[0] == word[0] and within_one_edit(w, word)
        )
        if near:
            groups[i] = (*group, *near[:MAX_CORRECTIONS])
            hits[i] = _hits(db, groups[i])
    seen: dict[int, int] = {}
    for rows in hits:
        for rowid in rows:
            seen[rowid] = seen.get(rowid, 0) + 1
    need = max(1, math.ceil(MIN_COVERAGE * len(groups)))
    # FTS5 lets a table choose its ranking function; ``rank`` then orders by it.
    db.execute(
        "INSERT INTO lookup(lookup, rank) VALUES('rank', ?)",
        (f"bm25({','.join(str(float(w)) for w in weights)})",),
    )
    ranked = db.execute(
        "SELECT rowid FROM lookup WHERE lookup MATCH ? ORDER BY rank, rowid",
        (_match([p for g in groups for p in g]),),
    )
    found = [rowid for (rowid,) in ranked if seen.get(rowid, 0) >= need]
    return found if limit is None else found[:limit]
