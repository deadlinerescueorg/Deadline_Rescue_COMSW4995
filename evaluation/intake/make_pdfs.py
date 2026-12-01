r"""Regenerate the multi-page stress-split PDFs from ``bundles.json``.

The development and held-out PDFs were produced once with ReportLab, which is
not a project dependency. The stress-split PDFs are instead written here with
pypdf (already a runtime dependency) so anyone can rebuild them exactly::

    python -m evaluation.intake.make_pdfs

Every PDF bundle that names a ``file`` is rendered from its ``document``
field: pages are separated by form feeds (``\f``) and each line becomes one
line of Helvetica text. Output is byte-for-byte deterministic.
"""

import sys
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path

from pypdf import PageObject, PdfWriter
from pypdf.generic import (
    ContentStream,
    DictionaryObject,
    NameObject,
)

from .run import ROOT, load_bundles

WIDTH, HEIGHT = 612, 792
MARGIN = 72
LEADING = 14
FONT_SIZE = 11


def escape(line: str) -> bytes:
    """Encode ``line`` as a PDF literal string body.

    Raises:
        ValueError: If ``line`` contains characters outside Latin-1, which the
            standard Helvetica encoding cannot show.
    """
    raw = line.encode("latin-1")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def content(lines: Sequence[str]) -> bytes:
    """Return a content stream that draws ``lines`` top to bottom."""
    ops = [
        b"BT",
        b"/F1 %d Tf" % FONT_SIZE,
        b"%d TL" % LEADING,
        b"%d %d Td" % (MARGIN, HEIGHT - MARGIN),
    ]
    ops += [b"(" + escape(line) + b") '" for line in lines]
    ops.append(b"ET")
    return b"\n".join(ops)


def render(document: str) -> bytes:
    """Render a form-feed separated document as a text PDF."""
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        }
    )
    for text in document.split("\f"):
        page: PageObject = writer.add_blank_page(width=WIDTH, height=HEIGHT)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = ContentStream(None, None)
        stream.set_data(content([line for line in text.splitlines() if line]))
        page.replace_contents(stream)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def main(argv: Sequence[str] | None = None) -> int:
    """Write every stress-split PDF next to ``bundles.json``."""
    del argv  # No options; accepted for symmetry with ``run.main``.
    for case in load_bundles():
        if case["format"] == "pdf" and "file" in case:
            path: Path = ROOT / case["file"]
            path.write_bytes(render(case["document"]))
            print(path.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
