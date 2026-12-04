"""PDF reading: hostile content streams, time limits and page attribution."""

import os
import tempfile
import time
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import ContentStream, DictionaryObject, NameObject

from evaluation.intake.make_pdfs import render
from intake import pdf
from intake.api import app
from intake.documents import DocumentError, pdf_pages, read_pdf


def hostile_pdf(operations: int = 300_000) -> bytes:
    """Build a ~4 KB PDF whose compressed content stream inflates to ~2 MB.

    pypdf needs ~15 s to extract text from the resulting page.
    """
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    stream = ContentStream(None, None)
    stream.set_data(b"BT /F1 1 Tf " + b"(a) Tj " * operations + b"ET")
    page.replace_contents(stream)
    page.compress_content_streams()
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


class HostilePdfTests(unittest.TestCase):
    """Small files that would take minutes to read are rejected quickly."""

    def test_inflated_content_stream_is_rejected_fast(self) -> None:
        """The decoded content-stream cap fires before text extraction."""
        data = hostile_pdf()
        self.assertLess(len(data), 8 * 1024)
        began = time.perf_counter()
        with self.assertRaisesRegex(DocumentError, "Page 1 is too complex"):
            pdf_pages(data)
        self.assertLess(time.perf_counter() - began, 3)

    def test_total_content_cap(self) -> None:
        """Many moderately large pages share one decoded-content budget."""
        data = render("\f".join(["x" * 80] * 3))
        with (
            patch.object(pdf, "MAX_PAGE_CONTENT", 10_000),
            patch.object(pdf, "MAX_CONTENT", 300),
            self.assertRaisesRegex(DocumentError, "Page 3 is too complex"),
        ):
            read_pdf(data)

    def test_time_limit(self) -> None:
        """Reading stops at the wall-clock limit with a student-safe message."""
        with (
            patch.object(pdf, "TIME_LIMIT_SECONDS", 0.001),
            self.assertRaisesRegex(DocumentError, "took too long"),
        ):
            pdf_pages(render("Lab 1 due Friday"))


class InProcessReadTests(unittest.TestCase):
    """``read_pdf`` in-process matches the bounded ``pdf_pages`` call.

    Child processes are not traced by coverage, so these cases also exercise
    the reader's success and rejection paths in this process.
    """

    def test_same_results_in_and_out_of_the_sandbox(self) -> None:
        """Text, blank and over-long PDFs behave identically in both paths."""
        text = render("Lab 1 due Friday\fLab 2 due Monday")
        self.assertEqual(read_pdf(text), pdf_pages(text))
        writer = PdfWriter()
        for _ in range(pdf.MAX_PAGES + 1):
            writer.add_blank_page(width=612, height=792)
        out = BytesIO()
        writer.write(out)
        for data, message in (
            (render(""), "No selectable text"),
            (out.getvalue(), "at most 50 pages"),
        ):
            with self.subTest(message=message):
                for read in (read_pdf, pdf_pages):
                    with self.assertRaisesRegex(DocumentError, message):
                        read(data)


class PageAttributionTests(unittest.TestCase):
    """Candidates keep the page they were found on."""

    def setUp(self) -> None:
        """Point the API at a throwaway SQLite database."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, DEADLINE_DB=str(Path(tmp.name) / "data.db"))
        env.start()
        self.addCleanup(env.stop)

    def test_multi_page_pdf(self) -> None:
        """Each candidate reports its own page; the course carries across pages."""
        data = render(
            "COMS W4111 Databases\nLab 1 due Nov 30, 2026 at 5 PM\f"
            "Reading list only\f"
            "Project 2 due Dec 4, 2026 at 11:59 p.m."
        )
        self.assertEqual(
            pdf_pages(data)[1], "Reading list only", "page text keeps its page"
        )
        rows = (
            TestClient(app)
            .post(
                "/api/intake/parse/pdf",
                files={"file": ("syllabus.pdf", data)},
                headers={"X-Requested-With": "deadline-rescue"},
            )
            .json()
        )
        self.assertEqual(
            [(r["title"], r["course"], r["page"], r["due"]) for r in rows],
            [
                ("Lab 1", "COMS W4111", 1, "2026-11-30T17:00"),
                ("Project 2", "COMS W4111", 3, "2026-12-04T23:59"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
