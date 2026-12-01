"""Compare a fresh evaluation run against the committed results file.

The evaluations in this repository (intake 24-bundle, scheduling 60-scenario,
agent adversarial) are deterministic apart from wall-clock measurements and
the interpreter that produced them. CI reruns each one and calls this script
to prove that the committed JSON still matches what the code produces, so a
results file cannot silently go stale.

Usage (from the repository root)::

    python -m scripts.compare_results COMMITTED.json FRESH.json
    python -m scripts.compare_results COMMITTED.json FRESH.json --ignore 'cost*'

Object keys whose name matches any ``--ignore`` glob (case-insensitive) are
skipped at every depth, together with everything beneath them. The defaults
cover latency/timing fields and the ``runtime`` block (Python and OR-Tools
versions). Every other difference is reported with a JSON path, and the exit
status is 1 when anything differs, 2 when a file cannot be read.
"""

import argparse
import json
import sys
from collections.abc import Iterable, Sequence
from fnmatch import fnmatchcase
from pathlib import Path

# A parsed JSON document: dicts, lists, str, int, float, bool or None.
JSON = object

DEFAULT_IGNORES: tuple[str, ...] = (
    "*latency*",
    "*elapsed*",
    "*duration*",
    "*timing*",
    "*_seconds",
    "runtime",
)

# Differences beyond this many are summarized rather than printed one by one.
MAX_REPORTED = 50
# Values longer than this are clipped in difference messages.
MAX_VALUE_CHARS = 120


def _ignored(key: str, patterns: Iterable[str]) -> bool:
    """Report whether an object key matches one of the ignore globs."""
    lowered = key.lower()
    return any(fnmatchcase(lowered, pattern.lower()) for pattern in patterns)


def _show(value: JSON) -> str:
    """Render a JSON value compactly for a difference message."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    if len(text) <= MAX_VALUE_CHARS:
        return text
    return text[: MAX_VALUE_CHARS - 3] + "..."


def compare(
    expected: JSON,
    actual: JSON,
    ignore: Sequence[str] = DEFAULT_IGNORES,
    path: str = "$",
) -> list[str]:
    """List the differences between two JSON documents.

    Args:
        expected: The committed document.
        actual: The freshly generated document.
        ignore: Glob patterns for object keys to skip at any depth.
        path: JSON path of ``expected`` within the root document.

    Returns:
        One human-readable line per difference, in document order. An empty
        list means the documents match once ignored keys are removed.
    """
    if isinstance(expected, dict) and isinstance(actual, dict):
        differences: list[str] = []
        for key in sorted(set(expected) | set(actual)):
            if _ignored(key, ignore):
                continue
            child = f"{path}.{key}"
            if key not in actual:
                differences.append(f"{child}: missing from fresh run")
            elif key not in expected:
                differences.append(f"{child}: not in committed results")
            else:
                differences += compare(expected[key], actual[key], ignore, child)
        return differences
    if isinstance(expected, list) and isinstance(actual, list):
        differences = []
        if len(expected) != len(actual):
            differences.append(
                f"{path}: committed has {len(expected)} items, "
                f"fresh run has {len(actual)}"
            )
        for index, (old, new) in enumerate(zip(expected, actual, strict=False)):
            differences += compare(old, new, ignore, f"{path}[{index}]")
        return differences
    # bool is a subclass of int, so compare types too: true must not equal 1.
    if type(expected) is not type(actual) or expected != actual:
        return [f"{path}: committed {_show(expected)}, fresh {_show(actual)}"]
    return []


def _load(path: Path) -> JSON:
    """Read one JSON file."""
    loaded: JSON = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def main(argv: Sequence[str] | None = None) -> int:
    """Compare two results files and print any differences.

    Returns:
        0 when they match, 1 when they differ, 2 when a file is unreadable.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("committed", type=Path, help="results file in the repo")
    parser.add_argument("fresh", type=Path, help="results from a new run")
    parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="GLOB",
        help="extra object-key glob to skip (repeatable); "
        f"always skipped: {', '.join(DEFAULT_IGNORES)}",
    )
    args = parser.parse_args(argv)
    try:
        committed, fresh = _load(args.committed), _load(args.fresh)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    differences = compare(committed, fresh, (*DEFAULT_IGNORES, *args.ignore))
    if not differences:
        print(f"{args.committed}: matches the fresh run")
        return 0
    print(
        f"{args.committed}: {len(differences)} difference(s) from the fresh run. "
        "Rerun the evaluation and commit its output if the change is intended."
    )
    for line in differences[:MAX_REPORTED]:
        print(f"  {line}")
    if len(differences) > MAX_REPORTED:
        print(f"  ... and {len(differences) - MAX_REPORTED} more")
    return 1


if __name__ == "__main__":
    sys.exit(main())
