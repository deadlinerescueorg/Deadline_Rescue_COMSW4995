"""PDF text extraction with hard limits on size, complexity and time.

:func:`pdf_pages` is the entry point: it rejects anything that is not a
selectable-text PDF, then runs :func:`read_pdf` in a bounded child process
(see :mod:`intake.sandbox`) so a hostile file cannot hang or exhaust the
server. :class:`DocumentError` carries messages that are safe to show the
student; :mod:`intake.documents` re-exports it and these limits for callers.
"""

from io import BytesIO

from pypdf import PdfReader

from .sandbox import Budget, bounded

MAX_TEXT = 80_000
MAX_PAGES = 50
# Decoded content-stream bytes per page and per document. A dense text page is
# typically 10-60 KB; pypdf interprets roughly 120 KB of operators per second.
MAX_PAGE_CONTENT = 512 * 1024
MAX_CONTENT = 4 * 1024 * 1024
TIME_LIMIT_SECONDS = 15.0
PDF_UNREADABLE = "The PDF could not be read. Try pasting its text."
PDF_TIMED_OUT = (
    "The PDF took too long to read. Paste the assignment instructions instead."
)


class DocumentError(ValueError):
    """A document problem whose message can be shown to the student."""


def pdf_pages(data: bytes) -> list[str]:
    """Return the selectable text of each page of a PDF.

    Reading runs in a child process limited to ``TIME_LIMIT_SECONDS`` (see
    :func:`read_pdf` for the size limits checked inside it).

    Raises:
        DocumentError: If the bytes are not a readable, unlocked, text-bearing
            PDF within the page, content, text and time limits.
    """
    if not data.startswith(b"%PDF-"):
        raise DocumentError("Choose a selectable-text PDF.")
    budget = Budget(TIME_LIMIT_SECONDS, DocumentError, PDF_TIMED_OUT, PDF_UNREADABLE)
    return bounded(read_pdf, data, budget)


def read_pdf(data: bytes) -> list[str]:
    """Read PDF text in-process; :func:`pdf_pages` bounds the call.

    Before extracting a page's text, its decoded content stream is measured:
    a few kilobytes of compressed operators can inflate to megabytes that take
    pypdf tens of seconds per page to interpret.

    Raises:
        DocumentError: As for :func:`pdf_pages`, except the time limit.
    """
    try:
        pages = _extract_pages(PdfReader(BytesIO(data)))
    except DocumentError:
        raise
    except Exception as exc:
        # pypdf failures (including its ValueErrors) are not student-friendly.
        raise DocumentError(PDF_UNREADABLE) from exc
    if not any(p.strip() for p in pages):
        raise DocumentError(
            "No selectable text was found. Paste the assignment instructions."
        )
    return pages


def _extract_pages(reader: PdfReader) -> list[str]:
    """Extract each page's text, measuring its content stream first.

    Raises:
        DocumentError: If the PDF is locked, too long, or a page is too
            complex, or the text is too long.
    """
    if reader.is_encrypted or len(reader.pages) > MAX_PAGES:
        raise DocumentError(f"Use an unlocked PDF with at most {MAX_PAGES} pages.")
    pages = []
    size = content_size = 0
    for number, page in enumerate(reader.pages, 1):
        stream = page.get_contents()
        page_content = len(stream.get_data()) if stream is not None else 0
        content_size += page_content
        if page_content > MAX_PAGE_CONTENT or content_size > MAX_CONTENT:
            raise DocumentError(
                f"Page {number} is too complex to read. "
                "Paste the assignment instructions instead."
            )
        content = page.extract_text() or ""
        size += len(content)
        if size > MAX_TEXT:
            raise DocumentError("Use a shorter PDF or paste the relevant section.")
        pages.append(content)
    return pages
