"""Tests for the offline Markdown link and anchor checker."""

import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from scripts.check_markdown_links import check, main, markdown_files, slugify


class LinkCheckTests(unittest.TestCase):
    """Relative links, anchors and skipped content in a throwaway repository."""

    def setUp(self) -> None:
        """Create an empty repository folder for each test."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def write(self, name: str, text: str) -> None:
        """Write a file under the temporary root, creating parent folders."""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_valid_links_pass(self) -> None:
        """Files, folders, headings, repeated headings and HTML anchors resolve."""
        self.write(
            "docs/guide.md",
            "# Guide\n\n## Set up `uv` *fast*\n\n## Notes\n\n## Notes\n\n"
            '<a id="Top"></a>\n',
        )
        self.write("src/app.py", "")
        self.write(
            "README.md",
            "[guide](docs/guide.md#set-up-uv-fast) [again](docs/guide.md#notes-1)\n"
            "[folder](src/) [code](src/app.py#L1) [html](docs/guide.md#top)\n"
            "![badge](<docs/guide.md>) [self](#readme) [web](https://example.com/x)\n"
            "[mail](mailto:a@b.c)\n\n# Readme\n\n[ref]: docs/guide.md#guide\n",
        )
        self.assertEqual(check(self.root), [])

    def test_broken_files_and_anchors_are_reported_with_lines(self) -> None:
        """A missing file and a missing heading each give one located error."""
        self.write("docs/guide.md", "# Guide\n")
        self.write(
            "README.md",
            "# Readme\n\n[gone](docs/missing.md)\n[bad](docs/guide.md#nowhere)\n"
            "[local](#nothing)\n",
        )
        errors = check(self.root)
        self.assertEqual(len(errors), 3)
        self.assertTrue(errors[0].startswith("README.md:3: broken link"))
        self.assertIn("does not exist", errors[0])
        self.assertIn("#nowhere", errors[1])
        self.assertTrue(errors[2].startswith("README.md:5:"))

    def test_code_blocks_and_spans_are_ignored(self) -> None:
        """Links shown as code are examples, not navigation."""
        self.write(
            "README.md",
            "```md\n~~~\n[x](missing.md)\n````\n\n~~~\n[y](gone.md)\n~~~\n\n"
            "Use `[z](absent.md)` here.\n",
        )
        self.assertEqual(check(self.root), [])

    def test_balanced_parentheses_stay_in_the_destination(self) -> None:
        """``[x](docs/guide(v2).md)`` is a valid link to ``guide(v2).md``."""
        self.write("docs/guide(v2).md", "# Guide\n")
        self.write(
            "README.md",
            '[v2](docs/guide(v2).md) [titled](docs/guide(v2).md#guide "Guide")\n'
            "[gone](docs/guide(v3).md)\n",
        )
        errors = check(self.root)
        self.assertEqual(len(errors), 1)
        self.assertIn("guide(v3).md does not exist", errors[0])

    def test_a_fence_with_trailing_text_does_not_close_a_block(self) -> None:
        """Only whitespace may follow a closing fence, so ``~~~ example`` is text."""
        self.write("README.md", "~~~text\n~~~ example\n[x](missing.md)\n~~~\n")
        self.assertEqual(check(self.root), [])

    def test_setext_headings_define_anchors(self) -> None:
        """``Guide`` underlined with ``=`` or ``-`` is a heading; a break is not."""
        self.write(
            "README.md",
            "Guide\n=====\n\nMore notes\n---\n\nText\n\n---\n\n"
            "[back](#guide) [notes](#more-notes) [rule](#text)\n",
        )
        errors = check(self.root)
        self.assertEqual(len(errors), 1)
        self.assertIn("#text", errors[0])

    def test_local_only_folders_are_skipped(self) -> None:
        """Markdown in dependencies and virtualenvs is not checked."""
        self.write("intake/ui/node_modules/pkg/README.md", "[x](missing.md)\n")
        self.write(".venv/lib/README.md", "[x](missing.md)\n")
        self.write("README.md", "# Fine\n")
        self.assertEqual(markdown_files(self.root), [self.root / "README.md"])

    def test_slugify_matches_github(self) -> None:
        """Punctuation is dropped; spaces become hyphens; case is lowered."""
        self.assertEqual(slugify("P2: Scheduling & export"), "p2-scheduling--export")
        self.assertEqual(slugify("See [the API](api.md)"), "see-the-api")
        self.assertEqual(slugify("Run `pytest` <br> now"), "run-pytest--now")

    def test_main_reports_and_exits_nonzero(self) -> None:
        """The CLI prints each problem to stderr and fails only when there are any."""
        self.write("README.md", "[gone](missing.md)\n")
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(main([str(self.root)]), 1)
        self.assertIn("README.md:1: broken link", err.getvalue())
        self.write("README.md", "# Fine\n")
        self.assertEqual(main([str(self.root)]), 0)
