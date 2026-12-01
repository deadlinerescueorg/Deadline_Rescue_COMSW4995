"""Check that relative links in the repository's Markdown files resolve.

Every tracked ``.md`` file is scanned for inline links (``[text](target)``),
images and reference definitions (``[id]: target``). External links (any URL
scheme, such as ``https:`` or ``mailto:``) are skipped, so the check runs
offline. For each relative link it checks:

* the target file or directory exists, relative to the linking file; and
* when the link has a ``#fragment`` and points at Markdown (or at the same
  file), a heading in the target produces that anchor under GitHub's rules,
  or the target declares it with ``<a id="...">`` / ``<a name="...">``.

Links inside fenced code blocks and inline code spans are ignored. Run it from
the repository root (pre-commit does)::

    python scripts/check_markdown_links.py

It prints one ``path:line: message`` per broken link and exits 1 if any exist.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from urllib.parse import unquote

# Folders that hold generated, vendored or local-only Markdown.
SKIPPED_DIRS = frozenset(
    {".git", ".venv", "node_modules", "dist", ".claude", ".pytest_cache"}
)

FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
INLINE_CODE = re.compile(r"(`+)(?:.+?)\1")
# [text](target) or ![alt](target); the target may be <wrapped> and may carry
# a "title". Nested brackets one level deep cover [`code` [x]](y)-style text,
# and balanced parentheses one level deep keep docs/guide(v2).md whole.
INLINE_LINK = re.compile(
    r"!?\[(?:[^\[\]]|\[[^\[\]]*\])*\]"
    r"\(\s*(<[^>]*>|(?:[^()\s]|\([^()\s]*\))+)(?:\s+\"[^\"]*\")?\s*\)"
)
REFERENCE = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)")
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
# A setext underline: "Title" over "=====" or "-----".
SETEXT = re.compile(r"^\s{0,3}(?:=+|-+)\s*$")
# Lines that cannot be setext heading text: blank, ATX headings, list items,
# block quotes, tables and HTML blocks.
NOT_PARAGRAPH = re.compile(r"^\s*$|^\s{0,3}(?:#|[-*+]\s|\d+[.)]\s|>|\||<)")
HTML_ANCHOR = re.compile(r"<a\s[^>]*\b(?:id|name)=\"([^\"]+)\"", re.IGNORECASE)
SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
# Characters GitHub drops when it turns heading text into an anchor.
SLUG_DROP = re.compile(r"[^\w\- ]", re.UNICODE)


@dataclass(frozen=True)
class Link:
    """One relative link found in a Markdown file."""

    source: Path
    line: int
    target: str


def markdown_files(root: Path) -> list[Path]:
    """Return every Markdown file under ``root``, skipping local-only folders."""
    return sorted(
        path
        for path in root.rglob("*.md")
        if not SKIPPED_DIRS.intersection(path.relative_to(root).parts)
    )


def _prose_lines(text: str) -> Iterator[tuple[int, str]]:
    """Yield ``(line number, line)`` for each line outside fenced code blocks."""
    fence: str | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        match = FENCE.match(line)
        if match:
            marker, rest = match.groups()
            if fence is None:
                fence = marker
                continue
            # A closing fence repeats the opening character at least as many
            # times and has nothing but whitespace after it.
            if marker.startswith(fence) and not rest.strip():
                fence = None
                continue
        if fence is None:
            yield number, line


def links_in(path: Path) -> list[Link]:
    """Return the relative links in one Markdown file."""
    found = []
    for number, raw_line in _prose_lines(path.read_text(encoding="utf-8")):
        line = INLINE_CODE.sub("", raw_line)  # code spans show links, not use them
        targets = [m.group(1) for m in INLINE_LINK.finditer(line)]
        reference = REFERENCE.match(line)
        if reference:
            targets.append(reference.group(1))
        for raw in targets:
            target = raw[1:-1] if raw.startswith("<") else raw
            if target and not SCHEME.match(target):
                found.append(Link(path, number, target))
    return found


def slugify(heading: str) -> str:
    """Turn heading text into the anchor GitHub generates for it."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)  # links keep their text
    text = re.sub(r"<[^>]+>", "", text)  # inline HTML tags
    text = text.replace("`", "").replace("*", "")
    return SLUG_DROP.sub("", text.strip().lower()).replace(" ", "-")


@cache
def anchors(path: Path) -> frozenset[str]:
    """Return every anchor a Markdown file defines, numbering repeated headings."""
    seen: dict[str, int] = {}
    found: set[str] = set()
    text = path.read_text(encoding="utf-8")
    previous = ""
    for _, line in _prose_lines(text):
        found.update(anchor.lower() for anchor in HTML_ANCHOR.findall(line))
        heading = HEADING.match(line)
        title = heading.group(2) if heading else None
        # An underline after paragraph text makes that text a heading; after a
        # blank line, "---" is a thematic break instead.
        if title is None and SETEXT.match(line) and not NOT_PARAGRAPH.match(previous):
            title = previous.strip()
        previous = line
        if title is not None:
            slug = slugify(title)
            count = seen.get(slug, 0)
            seen[slug] = count + 1
            found.add(slug if count == 0 else f"{slug}-{count}")
    return frozenset(found)


def problem(link: Link) -> str | None:
    """Describe what is wrong with ``link``, or return None if it resolves."""
    path_part, _, fragment = link.target.partition("#")
    path_part = unquote(path_part.split("?", 1)[0])
    target = (link.source.parent / path_part).resolve() if path_part else link.source
    if not target.exists():
        return f"broken link {link.target!r}: {path_part} does not exist"
    if (
        fragment
        and target.suffix == ".md"
        and target.is_file()
        and unquote(fragment).lower() not in anchors(target)
    ):
        return f"broken link {link.target!r}: no heading or anchor #{fragment}"
    return None


def check(root: Path) -> list[str]:
    """Return ``path:line: message`` for every broken relative link under root."""
    errors = []
    for path in markdown_files(root):
        for link in links_in(path):
            message = problem(link)
            if message:
                errors.append(f"{path.relative_to(root)}:{link.line}: {message}")
    return errors


def main(argv: Sequence[str] | None = None) -> int:
    """Check the repository (or the directory given as the only argument)."""
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path(args[0] if args else ".").resolve()
    errors = check(root)
    for error in errors:
        sys.stderr.write(error + "\n")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
