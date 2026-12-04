"""Quoted-source answers: passage search and verbatim quote validation.

The server stores the source excerpt of every confirmed assignment, with the
document name and page it came from. Those excerpts are the student's
"documents" for question answering. Two steps keep an answer grounded, the
same approach ``intake.assisted`` uses for extraction:

1. :func:`search_passages` cuts the excerpts into short passages and ranks them
   with the shared keyword retrieval in :mod:`intake.lexical` (course filter,
   aliases, typo correction, bm25 relevance floor).
2. :func:`validate_quote` accepts a quote only if, after the same whitespace,
   dash and quote folding as extraction, it occurs verbatim in the stored text
   of the document the quote claims to come from. A quote that fails is
   dropped; the model's wording of the answer is never trusted as evidence.
"""

import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from pydantic import BaseModel

from intake import lexical
from intake.assisted import normalize

# Longest passage shown to the model, and the target when cutting a document.
MAX_PASSAGE_CHARS = 700
# Passages returned by one search.
MAX_RESULTS = 5
# A quote must be a real phrase, not a word that happens to occur anywhere,
# and short enough to read at a glance.
MIN_QUOTE_CHARS = 12
MAX_QUOTE_CHARS = 500
# bm25 weights for the search table's columns: id, course, source, text.
WEIGHTS = (0.0, 2.0, 1.0, 1.0)
# What the student is told when nothing in their documents grounds an answer.
NOT_FOUND_REPLY = (
    "I couldn't find that in your uploaded documents, so I won't guess. "
    "It may be in a document you haven't added yet, or worded differently. "
    "Check with your instructor if you can't find it, and I'm happy to help "
    "with the rest of your plan in the meantime."
)

_NON_ALNUM = re.compile(r"[\W_]+")


class Citation(BaseModel):
    """One validated quote and where it came from."""

    source: str
    page: int | None
    course: str
    quote: str


@dataclass(frozen=True)
class Passage:
    """A short stretch of one stored document, addressable by ``id``."""

    id: str
    source: str
    page: int | None
    course: str
    text: str
    document: str


def _same_course(wanted: str, course: str) -> bool:
    """Report whether ``course`` is ``wanted``, ignoring case and punctuation."""
    key = _NON_ALNUM.sub("", wanted.casefold())
    return not key or key == _NON_ALNUM.sub("", course.casefold())


def cut(document: str) -> list[str]:
    """Cut ``document`` into passages of about :data:`MAX_PASSAGE_CHARS`.

    Cuts fall on line breaks where possible so a clause stays whole; a single
    longer line is sliced.
    """
    passages: list[str] = []
    current = ""
    for raw in document.splitlines():
        rest = raw.strip()
        while len(rest) > MAX_PASSAGE_CHARS:
            if current:
                passages.append(current)
                current = ""
            passages.append(rest[:MAX_PASSAGE_CHARS])
            rest = rest[MAX_PASSAGE_CHARS:].lstrip()
        if current and len(current) + len(rest) + 1 > MAX_PASSAGE_CHARS:
            passages.append(current)
            current = ""
        current = f"{current}\n{rest}".strip() if rest else current
    if current:
        passages.append(current)
    return passages


def search_passages(
    tasks: Iterable[Mapping[str, object]],
    query: str,
    course: str = "",
    first_id: int = 1,
) -> list[Passage]:
    """Return the passages of saved assignment excerpts that answer ``query``.

    Each distinct (document, page, text) is searched once, however many
    assignments cite it. Only the ``tasks`` the caller passes are searched, so
    the caller's own workspace is the whole corpus. Passage ids (``p1``...)
    follow rank order starting at ``first_id``, so a caller can keep them unique
    across several searches.
    """
    found: dict[tuple[str, int | None, str], str] = {}
    for task in tasks:
        text = str(task.get("excerpt") or "")
        task_course = str(task.get("course") or "")
        if not text.strip() or not _same_course(course, task_course):
            continue
        raw_page = task.get("page")
        page = raw_page if isinstance(raw_page, int) else None
        source = str(task.get("source") or "document")
        found.setdefault((source, page, text), task_course)
    rows = [
        (source, page, task_course, document, chunk)
        for (source, page, document), task_course in found.items()
        for chunk in cut(document)
    ]
    if not rows or not lexical.terms(query):
        return []
    db = sqlite3.connect(":memory:")
    try:
        db.execute(
            "CREATE VIRTUAL TABLE lookup USING fts5("
            f"id UNINDEXED,course,source,text,tokenize='{lexical.TOKENIZER}')"
        )
        db.executemany(
            "INSERT INTO lookup(rowid,id,course,source,text) VALUES(?,?,?,?,?)",
            [(n, str(n), r[2], r[0], r[4]) for n, r in enumerate(rows, 1)],
        )
        ranked = lexical.ranked_rowids(db, query, WEIGHTS, MAX_RESULTS)
    finally:
        db.close()
    return [
        Passage(
            f"p{rank}",
            source=rows[rowid - 1][0],
            page=rows[rowid - 1][1],
            course=rows[rowid - 1][2],
            text=rows[rowid - 1][4],
            document=rows[rowid - 1][3],
        )
        for rank, rowid in enumerate(ranked, first_id)
    ]


def validate_quote(passage: Passage, quote: str) -> bool:
    """Report whether ``quote`` appears verbatim in ``passage``'s document.

    Both sides are folded with :func:`intake.assisted.normalize` (spacing,
    typographic dashes and quotes, compatibility forms), so a quote that
    differs only in line breaks still matches, but any changed word fails.
    The whole stored document counts, not just the passage, so a quote that
    runs across a passage boundary is still honest.
    """
    wanted = normalize(quote)
    if not MIN_QUOTE_CHARS <= len(wanted) <= MAX_QUOTE_CHARS:
        return False
    return wanted in normalize(passage.document)
