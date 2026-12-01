"""Tests for the committed-versus-fresh evaluation results comparison."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from scripts.compare_results import MAX_REPORTED, compare, main

SCHEDULING_LIKE = {
    "runtime": {"python_version": "3.13.12", "ortools_version": "9.15.6755"},
    "solver": {
        "cases": [
            {"case_id": "busy-01", "latency_ms": 3.0, "status": "optimal"},
            {"case_id": "missed-01", "latency_ms": 1.0, "status": "optimal"},
        ],
        "overall": {"correct_status": 2, "latency_ms_p50": 2.0},
    },
}


class CompareTests(unittest.TestCase):
    """The structural diff and its ignore rules."""

    def test_identical_documents_match(self) -> None:
        """Equal documents produce no differences."""
        self.assertEqual(compare(SCHEDULING_LIKE, SCHEDULING_LIKE), [])

    def test_latency_and_runtime_are_ignored_at_any_depth(self) -> None:
        """Timing fields and the interpreter version never count as drift."""
        fresh = json.loads(json.dumps(SCHEDULING_LIKE))
        fresh["runtime"]["python_version"] = "3.12.1"
        fresh["solver"]["cases"][0]["latency_ms"] = 99.9
        fresh["solver"]["overall"]["latency_ms_p50"] = 50.0
        self.assertEqual(compare(SCHEDULING_LIKE, fresh), [])

    def test_changed_value_is_reported_with_its_path(self) -> None:
        """A real result change names the JSON path and both values."""
        fresh = json.loads(json.dumps(SCHEDULING_LIKE))
        fresh["solver"]["cases"][1]["status"] = "infeasible"
        self.assertEqual(
            compare(SCHEDULING_LIKE, fresh),
            ['$.solver.cases[1].status: committed "optimal", fresh "infeasible"'],
        )

    def test_missing_and_extra_keys_are_reported(self) -> None:
        """Keys present on only one side are differences."""
        self.assertEqual(
            compare({"a": 1, "b": 2}, {"a": 1, "c": 3}),
            ["$.b: missing from fresh run", "$.c: not in committed results"],
        )

    def test_list_length_change_is_reported(self) -> None:
        """A scenario added or removed changes the list length."""
        differences = compare([{"x": 1}], [{"x": 1}, {"x": 2}])
        self.assertEqual(differences, ["$: committed has 1 items, fresh run has 2"])

    def test_bool_and_int_are_not_interchangeable(self) -> None:
        """``true`` and ``1`` compare equal in Python but not in the results."""
        self.assertEqual(len(compare({"passed": True}, {"passed": 1})), 1)

    def test_type_change_is_reported(self) -> None:
        """An object replaced by a scalar is one difference."""
        self.assertEqual(
            compare({"usage": {"tokens": 1}}, {"usage": None}),
            ['$.usage: committed {"tokens": 1}, fresh null'],
        )

    def test_extra_ignore_globs_and_case_insensitivity(self) -> None:
        """Callers can skip more keys; matching ignores case."""
        self.assertEqual(compare({"Cost": 1}, {"Cost": 2}, ignore=("cost",)), [])
        self.assertEqual(compare({"Elapsed_MS": 1}, {"Elapsed_MS": 2}), [])

    def test_long_values_are_truncated(self) -> None:
        """Large values are clipped in messages."""
        (line,) = compare("a" * 500, "b")
        self.assertIn("...", line)
        self.assertLess(len(line), 200)


class MainTests(unittest.TestCase):
    """The command-line entry point."""

    def setUp(self) -> None:
        """Create a scratch folder for results files."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name: str, document: object) -> str:
        """Write a JSON file and return its path."""
        path = self.folder / name
        path.write_text(json.dumps(document), encoding="utf-8")
        return str(path)

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        """Run the CLI and capture its exit status and output."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(list(argv))
        return status, out.getvalue(), err.getvalue()

    def test_match_exits_zero(self) -> None:
        """Matching files exit 0."""
        committed = self.write("a.json", SCHEDULING_LIKE)
        status, out, _ = self.run_main(committed, self.write("b.json", SCHEDULING_LIKE))
        self.assertEqual(status, 0)
        self.assertIn("matches", out)

    def test_difference_exits_one_and_lists_paths(self) -> None:
        """A drifted file exits 1 and prints the path."""
        status, out, _ = self.run_main(
            self.write("a.json", {"passed": True}),
            self.write("b.json", {"passed": False}),
        )
        self.assertEqual(status, 1)
        self.assertIn("$.passed", out)

    def test_cli_ignore_option(self) -> None:
        """``--ignore`` adds to the default globs."""
        status, _, _ = self.run_main(
            self.write("a.json", {"cost": 1}),
            self.write("b.json", {"cost": 2}),
            "--ignore",
            "cost",
        )
        self.assertEqual(status, 0)

    def test_many_differences_are_summarized(self) -> None:
        """Output stays bounded when everything changed."""
        count = MAX_REPORTED + 5
        status, out, _ = self.run_main(
            self.write("a.json", list(range(count))),
            self.write("b.json", [n + 1 for n in range(count)]),
        )
        self.assertEqual(status, 1)
        self.assertIn("and 5 more", out)

    def test_unreadable_file_exits_two(self) -> None:
        """A missing or malformed file is an error, not a match."""
        good = self.write("a.json", {})
        status, _, err = self.run_main(good, str(self.folder / "missing.json"))
        self.assertEqual(status, 2)
        self.assertIn("error", err)
        bad = self.folder / "bad.json"
        bad.write_text("{", encoding="utf-8")
        self.assertEqual(self.run_main(good, str(bad))[0], 2)
