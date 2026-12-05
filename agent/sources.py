"""Quoted-source answers: passage search and verbatim quote validation.

The server keeps the full extracted text of each document the student saved
assignments from (see :mod:`intake.library`), cut into short chunks with the
document name and page. Assignments saved before that keep only their source
excerpt, which is searched instead. Two steps keep an answer grounded, the
same approach ``intake.assisted`` uses for extraction:

1. :func:`search_passages` ranks the chunks with the shared keyword retrieval
   in :mod:`intake.lexical` (course filter, aliases, typo correction, bm25
   relevance floor).
2. :func:`validate_quote` accepts a quote only if, after the same whitespace,
   dash and quote folding as extraction, it occurs verbatim in the whole
   stored text of the document the quote claims to come from. A quote that
   fails is dropped; the model's wording of the answer is never trusted as evidence.
"""

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from intake import lexical
from intake.assisted import normalize
from intake.library import Piece

from .messages import Lang
from .messages import text as message_text

# Passages returned by one search.
MAX_RESULTS = 5
# A quote must be a real phrase, not a word that happens to occur anywhere,
# and short enough to read at a glance.
MIN_QUOTE_CHARS = 12
MAX_QUOTE_CHARS = 500
# bm25 weights for the search table's columns: id, course, source, text.
WEIGHTS = (0.0, 2.0, 1.0, 1.0)
# What the student is told when nothing in their documents grounds an answer.
# English forms; :func:`not_found_core` and friends give any language.
NOT_FOUND_CORE = message_text("en", "not_found_core")
NOT_FOUND_REPLY = NOT_FOUND_CORE + message_text("en", "not_found_tail")
# Stands in for quotation marks the model put around text no citation backs.
UNVERIFIED_QUOTE = message_text("en", "unverified_quote")
# Text in straight or curly double quotes, line breaks allowed. The length
# floor is applied after folding (a ligature can grow), so short raw spans
# match here; the cap stops stray inch marks pairing up across a long reply.
_QUOTED = re.compile(r'"([^"]{1,600})"|\u201c([^\u201c\u201d]{1,600})\u201d')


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
    page_texts: tuple[tuple[int | None, str], ...] = ()


def search_passages(
    pieces: Sequence[Piece], query: str, first_id: int = 1
) -> list[Passage]:
    """Return the ``pieces`` that answer ``query``, best first.

    ``pieces`` come from :func:`intake.api.document_pieces`: the chunks of the
    owner's saved documents, plus the excerpts of assignments saved before
    documents were kept. Only the pieces the caller passes are searched, so
    the caller's own workspace is the whole corpus. Passage ids (``p1``...)
    follow rank order starting at ``first_id``, so a caller can keep them unique
    across several searches.
    """
    if not pieces or not lexical.terms(query):
        return []
    db = sqlite3.connect(":memory:")
    try:
        db.execute(
            "CREATE VIRTUAL TABLE lookup USING fts5("
            f"id UNINDEXED,course,source,text,tokenize='{lexical.TOKENIZER}')"
        )
        db.executemany(
            "INSERT INTO lookup(rowid,id,course,source,text) VALUES(?,?,?,?,?)",
            [(n, str(n), p.course, p.source, p.text) for n, p in enumerate(pieces, 1)],
        )
        ranked = lexical.ranked_rowids(db, query, WEIGHTS, MAX_RESULTS)
    finally:
        db.close()
    return [
        Passage(
            f"p{rank}",
            source=pieces[rowid - 1].source,
            page=pieces[rowid - 1].page,
            course=pieces[rowid - 1].course,
            text=pieces[rowid - 1].text,
            document=pieces[rowid - 1].document,
            page_texts=pieces[rowid - 1].page_texts,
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


def quote_page(passage: Passage, quote: str) -> int | None:
    """Return the page a validated ``quote`` is actually on.

    The model cites a passage, but a valid quote may come from elsewhere in the
    same document, so the page of the passage can be wrong. The passage's own
    page wins when the quote is in it; otherwise the first page whose text
    contains the quote; otherwise (a quote spanning a page break) the page
    where its first words appear, and last the passage's page.
    """
    wanted = normalize(quote)
    if wanted in normalize(passage.text):
        return passage.page
    pages = [(page, normalize(text)) for page, text in passage.page_texts]
    for page, text in pages:
        if wanted in text:
            return page
    head = wanted[: MIN_QUOTE_CHARS * 2]
    for page, text in pages:
        if head in text:
            return page
    return passage.page


def stored_text(passage: Passage, quote: str) -> str:
    """Return the slice of the stored document that matches a validated ``quote``.

    The match is found on the folded text (see :func:`validate_quote`), then
    mapped back to the original offsets so the student sees the document's own
    characters ("\u00bd" stays "\u00bd"). Runs of whitespace in the slice are
    collapsed to one space so a line break does not show. If the mapping cannot
    be built (combining sequences fold differently one character at a time),
    the folded quote is returned instead.
    """
    wanted = normalize(quote)
    document = passage.document
    folded: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for index, char in enumerate(document):
        for piece in " " if char.isspace() else normalize(char):
            if piece == " " and (not folded or folded[-1] == " "):
                if folded:
                    ends[-1] = index + 1
                continue
            folded.append(piece)
            starts.append(index)
            ends.append(index + 1)
    at = "".join(folded).find(wanted)
    if at < 0 or not wanted:
        return wanted
    return " ".join(document[starts[at] : ends[at + len(wanted) - 1]].split())


def neutralise_quotes(
    reply: str, citations: Sequence[Citation], language: Lang = "en"
) -> str:
    """Replace quoted text that no verified citation backs.

    Rule: any span of ``text`` inside straight or curly double quotation marks
    that is at least :data:`MIN_QUOTE_CHARS` long (after folding) is kept only
    if it occurs inside one of this turn's verified citation quotes. Otherwise
    the whole span, marks included, becomes :data:`UNVERIFIED_QUOTE` (in
    ``language``). Shorter quoted words, single quotes and unquoted claims are
    left alone.
    """
    backed = [normalize(c.quote) for c in citations]
    marker = message_text(language, "unverified_quote")

    def check(match: re.Match[str]) -> str:
        inner = normalize(match.group(1) or match.group(2))
        if len(inner) < MIN_QUOTE_CHARS or any(inner in b for b in backed):
            return match.group(0)
        return marker

    return _QUOTED.sub(check, reply)
