"""The student's saved documents: full text kept in searchable chunks.

Confirmed assignments keep only a short source excerpt. Questions such as
"what is the late policy?" are usually answered elsewhere in the same file, so
the document's whole extracted text is stored too, per workspace owner.

Lifecycle (the choice is *keep on confirm*):

1. **Stage.** Parsing a PDF or pasted text stores the text as a *pending*
   document (``saved = 0``) and tags every draft with its id. Pending
   documents are never searched or listed. They expire after
   :data:`PENDING_HOURS`, at most :data:`MAX_PENDING` are held per owner, and a
   workspace deletion removes them. Staging exists only so the browser does
   not have to upload the text a second time.
2. **Keep.** When the student confirms drafts that carry a document id, that
   document becomes *saved* (``saved = 1``). A file the student never
   confirms anything from is therefore not kept past the pending window.
3. **Delete.** The student can list and delete saved documents. Deleting an
   assignment keeps its document; deleting the document keeps the assignment
   and its excerpt.

Limits: a document over :data:`MAX_DOCUMENT_CHARS` is never stored; one owner
keeps at most :data:`MAX_DOCUMENTS` documents and :data:`MAX_LIBRARY_BYTES` of
text. A document that does not fit is skipped, never an error: the
assignments still save and Q&A falls back to their excerpts. Identical text is
stored once per owner (the id is the SHA-256 of the text).

Document text is never logged. Every query is scoped by ``owner``.
"""

import hashlib
import sqlite3
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from typing_extensions import TypedDict

from . import lexical
from .documents import MAX_TEXT
from .weights import Weight

# Documents above this many characters are not stored (parsing refuses more).
MAX_DOCUMENT_CHARS = MAX_TEXT
# Saved documents and total stored text bytes per owner.
MAX_DOCUMENTS = 30
MAX_LIBRARY_BYTES = 2 * 1024 * 1024
# Unconfirmed (staged) documents per owner, and how long they are held.
MAX_PENDING = 5
PENDING_HOURS = 24
# Longest passage shown to the model, and the target when cutting a document.
MAX_PASSAGE_CHARS = 700
# Pages are joined with a form feed when hashing, so page breaks count.
_PAGE_BREAK = "\f"


@dataclass(frozen=True)
class Piece:
    """One searchable stretch of a document.

    ``document`` is the whole text it was cut from (the stored document, or
    an assignment excerpt for work saved before documents were kept), which is
    what a quote is later validated against.
    """

    source: str
    page: int | None
    course: str
    document: str
    text: str
    # (page, text) for each page of ``document``, so a quote can be attributed
    # to the page it is actually on, not just the page of the chunk found.
    page_texts: tuple[tuple[int | None, str], ...] = ()


class SavedDocument(TypedDict):
    """A saved document as listed to its owner (never its text)."""

    id: str
    name: str
    course: str
    pages: int
    # Characters of extracted text (not bytes; the storage limit counts bytes).
    characters: int
    # The grading weights the document states (see intake.weights); empty
    # when it states none. Each row keeps its source quote and page.
    weights: list[Weight]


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


def digest(pages: Sequence[str]) -> str:
    """Return the document id: the SHA-256 of its page texts."""
    return hashlib.sha256(_PAGE_BREAK.join(pages).encode()).hexdigest()


def _forget(db: sqlite3.Connection, owner: str, ids: Iterable[str]) -> None:
    """Delete the given documents and their chunks for ``owner``."""
    for document in ids:
        db.execute(
            "DELETE FROM intake_document_chunks WHERE owner=? AND document=?",
            (owner, document),
        )
        db.execute(
            "DELETE FROM intake_document_weights WHERE owner=? AND document=?",
            (owner, document),
        )
        db.execute(
            "DELETE FROM intake_documents WHERE owner=? AND id=?", (owner, document)
        )


def purge_expired(db: sqlite3.Connection, now: datetime) -> None:
    """Delete every owner's unconfirmed documents held past :data:`PENDING_HOURS`.

    Not scoped to one owner on purpose: an owner who never uploads again would
    otherwise keep their pending text forever. Runs inside :func:`stage` and
    once per confirmation (``intake.api.save_tasks``), so it happens whenever
    any workspace uploads or confirms; ``intake_documents_pending`` keeps it
    an index range scan.
    """
    cutoff = (now - timedelta(hours=PENDING_HOURS)).isoformat()
    db.execute(
        "DELETE FROM intake_document_chunks WHERE (owner,document) IN"
        " (SELECT owner,id FROM intake_documents WHERE saved=0 AND created<?)",
        (cutoff,),
    )
    db.execute(
        "DELETE FROM intake_document_weights WHERE (owner,document) IN"
        " (SELECT owner,id FROM intake_documents WHERE saved=0 AND created<?)",
        (cutoff,),
    )
    db.execute(
        "DELETE FROM intake_documents WHERE saved=0 AND created<?",
        (cutoff,),
    )


def stage(
    db: sqlite3.Connection,
    owner: str,
    name: str,
    pages: Sequence[str],
    now: datetime,
) -> str | None:
    """Hold a parsed document as pending and return its id.

    Returns ``None`` when there is nothing to keep (no text) or the document is
    over :data:`MAX_DOCUMENT_CHARS`. Staging the same text again returns the
    same id: a saved document is left alone and a pending one is refreshed.
    Takes the write lock first, so concurrent uploads cannot jointly exceed
    :data:`MAX_PENDING` and a duplicate upload finds the first one's row.
    Expired pending documents (of every owner) are dropped, and the oldest
    pending one of this owner when :data:`MAX_PENDING` would be exceeded.
    """
    text = _PAGE_BREAK.join(pages)
    if not text.strip() or sum(map(len, pages)) > MAX_DOCUMENT_CHARS:
        return None
    document = digest(pages)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    purge_expired(db, now)
    known = db.execute(
        "SELECT saved FROM intake_documents WHERE owner=? AND id=?",
        (owner, document),
    ).fetchone()
    if known is not None:
        if not known[0]:
            db.execute(
                "UPDATE intake_documents SET created=? WHERE owner=? AND id=?",
                (now.isoformat(), owner, document),
            )
        return document
    pending = db.execute(
        "SELECT id FROM intake_documents WHERE owner=? AND saved=0"
        " ORDER BY created, id",
        (owner,),
    ).fetchall()
    _forget(
        db, owner, [row[0] for row in pending[: max(0, len(pending) - MAX_PENDING + 1)]]
    )
    chunks = [
        (owner, document, seq, page, chunk)
        for seq, (page, chunk) in enumerate(
            (page, chunk) for page, body in enumerate(pages, 1) for chunk in cut(body)
        )
    ]
    db.execute(
        "INSERT INTO intake_documents"
        "(owner,id,name,course,pages,size,characters,saved,created)"
        " VALUES (?,?,?,?,?,?,?,0,?)",
        (
            owner,
            document,
            name[:200],
            "",
            len(pages),
            len(text.encode()),
            sum(map(len, pages)),
            now.isoformat(),
        ),
    )
    db.executemany(
        "INSERT INTO intake_document_chunks(owner,document,seq,page,text)"
        " VALUES (?,?,?,?,?)",
        chunks,
    )
    return document


def store_weights(
    db: sqlite3.Connection, owner: str, document: str, weights: Sequence[Weight]
) -> None:
    """Keep the grading weights read from a staged or saved document.

    The rows follow the document: kept when it is saved, listed with it and
    deleted with it. A non-empty table replaces the earlier one (the same text
    parsed again, perhaps by the other reader); an empty one changes nothing.
    A document that is not held for ``owner`` gets no rows.
    """
    held = db.execute(
        "SELECT 1 FROM intake_documents WHERE owner=? AND id=?", (owner, document)
    ).fetchone()
    if held is None or not weights:
        return
    db.execute(
        "DELETE FROM intake_document_weights WHERE owner=? AND document=?",
        (owner, document),
    )
    db.executemany(
        "INSERT INTO intake_document_weights"
        "(owner,document,seq,category,percent,quote,page,reader)"
        " VALUES (?,?,?,?,?,?,?,?)",
        [
            (
                owner,
                document,
                seq,
                found["category"],
                found["percent"],
                found["quote"],
                found["page"],
                found["reader"],
            )
            for seq, found in enumerate(weights)
        ],
    )


def stored_weights(db: sqlite3.Connection, owner: str, document: str) -> list[Weight]:
    """Return the weights stored for one of ``owner``'s documents, in order."""
    rows = db.execute(
        "SELECT category,percent,quote,page,reader FROM intake_document_weights"
        " WHERE owner=? AND document=? ORDER BY seq",
        (owner, document),
    )
    return [
        Weight(category=r[0], percent=r[1], quote=r[2], page=r[3], reader=r[4])
        for r in rows
    ]


def keep(
    db: sqlite3.Connection, owner: str, document: str, course: str, now: datetime
) -> bool:
    """Save a staged document for ``owner``; report whether it is now kept.

    ``course`` is recorded the first time the document is saved; Q&A also
    matches a document by the course of any assignment that cites it. Returns
    ``False`` (and drops the staged text) when the document is unknown, was
    staged more than :data:`PENDING_HOURS` ago, or would exceed the owner's
    limits.
    """
    row = db.execute(
        "SELECT saved,size,created FROM intake_documents WHERE owner=? AND id=?",
        (owner, document),
    ).fetchone()
    if row is None:
        return False
    if row[0]:
        return True
    if row[2] < (now - timedelta(hours=PENDING_HOURS)).isoformat():
        _forget(db, owner, [document])
        return False
    count, used = db.execute(
        "SELECT COUNT(*),COALESCE(SUM(size),0) FROM intake_documents"
        " WHERE owner=? AND saved=1",
        (owner,),
    ).fetchone()
    if count >= MAX_DOCUMENTS or used + row[1] > MAX_LIBRARY_BYTES:
        _forget(db, owner, [document])
        return False
    db.execute(
        "UPDATE intake_documents SET saved=1,course=? WHERE owner=? AND id=?",
        (course[:200], owner, document),
    )
    return True


def listing(db: sqlite3.Connection, owner: str) -> list[SavedDocument]:
    """Return the owner's saved documents, newest first, without their text."""
    rows = db.execute(
        "SELECT id,name,course,pages,characters FROM intake_documents"
        " WHERE owner=? AND saved=1 ORDER BY created DESC, name, id",
        (owner,),
    )
    return [
        SavedDocument(
            id=r[0],
            name=r[1],
            course=r[2],
            pages=r[3],
            characters=r[4],
            weights=stored_weights(db, owner, r[0]),
        )
        for r in rows.fetchall()
    ]


def remove(db: sqlite3.Connection, owner: str, document: str) -> bool:
    """Delete one saved document and its text; report whether it existed."""
    found = db.execute(
        "SELECT 1 FROM intake_documents WHERE owner=? AND id=? AND saved=1",
        (owner, document),
    ).fetchone()
    if found is None:
        return False
    _forget(db, owner, [document])
    return True


def pieces(db: sqlite3.Connection, owner: str, course: str = "") -> list[Piece]:
    """Return the searchable chunks of the owner's saved documents.

    Only ``owner``'s rows are read. ``course`` limits the result to documents
    saved for that course or cited by an assignment of that course (see
    :func:`intake.lexical.same_course`), so a file covering two courses is
    found under both.
    """
    found: list[Piece] = []
    documents = db.execute(
        "SELECT id,name,course FROM intake_documents WHERE owner=? AND saved=1"
        " ORDER BY created, id",
        (owner,),
    ).fetchall()
    for document, name, doc_course in documents:
        cited = db.execute(
            "SELECT DISTINCT course FROM intake_tasks WHERE owner=? AND document=?",
            (owner, document),
        )
        courses = [doc_course, *(row[0] for row in cited)]
        if not any(lexical.same_course(course, c) for c in courses):
            continue
        chunks = db.execute(
            "SELECT page,text FROM intake_document_chunks WHERE owner=? AND document=?"
            " ORDER BY seq",
            (owner, document),
        ).fetchall()
        whole = "\n".join(text for _, text in chunks)
        by_page: dict[int | None, list[str]] = {}
        for page, text in chunks:
            by_page.setdefault(page, []).append(text)
        page_texts = tuple((p, "\n".join(t)) for p, t in by_page.items())
        found += [
            Piece(name, page, doc_course, whole, text, page_texts)
            for page, text in chunks
        ]
    return found


def saved_ids(db: sqlite3.Connection, owner: str) -> set[str]:
    """Return the ids of the owner's saved documents."""
    rows = db.execute(
        "SELECT id FROM intake_documents WHERE owner=? AND saved=1", (owner,)
    )
    return {row[0] for row in rows}


def excerpt_pieces(
    tasks: Iterable[Mapping[str, object]],
    course: str = "",
    skip: Collection[str] = frozenset(),
) -> list[Piece]:
    """Cut assignment excerpts into pieces: the fallback for older work.

    Tasks whose ``document`` is in ``skip`` (a saved document that already
    covers them) are left out. Each distinct (document, page, text) is cut
    once, however many assignments cite it.
    """
    found: dict[tuple[str, int | None, str], str] = {}
    for task in tasks:
        text = str(task.get("excerpt") or "")
        task_course = str(task.get("course") or "")
        if (
            not text.strip()
            or task.get("document") in skip
            or not lexical.same_course(course, task_course)
        ):
            continue
        raw_page = task.get("page")
        page = raw_page if isinstance(raw_page, int) else None
        source = str(task.get("source") or "document")
        found.setdefault((source, page, text), task_course)
    return [
        Piece(source, page, task_course, excerpt, chunk, ((page, excerpt),))
        for (source, page, excerpt), task_course in found.items()
        for chunk in cut(excerpt)
    ]
