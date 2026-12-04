"""Tests for the retrieval metrics, the labeled data and run determinism."""

import json
import unittest
from unittest.mock import patch

from evaluation.retrieval.fixtures import WORKSPACES
from evaluation.retrieval.metrics import (
    Scored,
    false_positive,
    percentile,
    recall_at_k,
    reciprocal_rank,
    summarize,
)
from evaluation.retrieval.queries import QUERIES, QUERY_TYPES
from evaluation.retrieval.run import evaluate, split_of


class MetricTests(unittest.TestCase):
    """The pure ranking functions."""

    def test_recall_at_k_counts_gold_found_in_prefix(self) -> None:
        """Recall is the fraction of gold items inside the first k results."""
        gold = frozenset({"a", "b"})
        self.assertEqual(recall_at_k(["x", "a", "b"], gold, 1), 0.0)
        self.assertEqual(recall_at_k(["a", "x", "b"], gold, 1), 0.5)
        self.assertEqual(recall_at_k(["a", "x", "b"], gold, 3), 1.0)
        self.assertEqual(recall_at_k([], gold, 5), 0.0)

    def test_recall_rejects_empty_gold_and_bad_k(self) -> None:
        """Recall is undefined for negatives and for k below one."""
        with self.assertRaisesRegex(ValueError, "no gold"):
            recall_at_k(["a"], frozenset(), 1)
        with self.assertRaisesRegex(ValueError, "at least 1"):
            recall_at_k(["a"], frozenset({"a"}), 0)

    def test_reciprocal_rank_uses_first_gold_item(self) -> None:
        """The first gold hit sets the rank; a miss scores zero."""
        gold = frozenset({"a", "b"})
        self.assertEqual(reciprocal_rank(["a", "b"], gold), 1.0)
        self.assertAlmostEqual(reciprocal_rank(["x", "y", "b", "a"], gold), 1 / 3)
        self.assertEqual(reciprocal_rank(["x"], gold), 0.0)
        with self.assertRaisesRegex(ValueError, "no gold"):
            reciprocal_rank(["a"], frozenset())

    def test_false_positive_is_any_result_in_top_k(self) -> None:
        """A negative query is wrong as soon as anything is returned."""
        self.assertFalse(false_positive([]))
        self.assertTrue(false_positive(["a"]))
        self.assertFalse(false_positive(["a", "b"], k=0))

    def test_percentile_is_nearest_rank(self) -> None:
        """Nearest-rank percentiles pick an observed value."""
        values = [5.0, 1.0, 3.0, 2.0, 4.0]
        self.assertEqual(percentile(values, 0.5), 3.0)
        self.assertEqual(percentile(values, 0.95), 5.0)
        self.assertEqual(percentile(values, 0.0), 1.0)
        with self.assertRaisesRegex(ValueError, "empty"):
            percentile([], 0.5)
        with self.assertRaisesRegex(ValueError, "between"):
            percentile(values, 1.5)

    def test_summarize_separates_positives_and_negatives(self) -> None:
        """Recall averages over positives and the FP rate over negatives only."""
        hit = Scored(("a",), frozenset({"a"}), 1.0)
        miss = Scored((), frozenset({"b"}), 3.0)
        clean = Scored((), frozenset(), 2.0)
        noisy = Scored(("z",), frozenset(), 2.0)
        summary = summarize([hit, miss, clean, noisy])
        self.assertEqual(summary["positive_queries"], 2)
        self.assertEqual(summary["negative_queries"], 2)
        self.assertEqual(summary["recall_at_1"], 0.5)
        self.assertEqual(summary["mrr"], 0.5)
        self.assertEqual(summary["false_positive_rate"], 0.5)
        self.assertEqual(summary["latency_ms_mean"], 2.0)

    def test_summarize_group_without_positives_has_no_recall(self) -> None:
        """A negatives-only group reports no recall rather than a fake zero."""
        summary = summarize([Scored((), frozenset(), 1.0)])
        self.assertIsNone(summary["recall_at_1"])
        self.assertEqual(summary["false_positive_rate"], 0.0)


def _without_latency(value: object) -> object:
    """Drop wall-clock fields so two runs can be compared exactly."""
    if isinstance(value, dict):
        return {k: _without_latency(v) for k, v in value.items() if "latency" not in k}
    if isinstance(value, list):
        return [_without_latency(v) for v in value]
    return value


class EvaluationTests(unittest.TestCase):
    """The labeled data and the end-to-end run."""

    def test_fixture_and_query_shape(self) -> None:
        """The data meets the stated size and variety bounds, with valid labels."""
        self.assertTrue(4 <= len(WORKSPACES) <= 6)
        for workspace in WORKSPACES:
            self.assertTrue(8 <= len(workspace.assignments) <= 20)
            self.assertTrue(2 <= len({a.course for a in workspace.assignments}) <= 4)
        keys = {a.key for w in WORKSPACES for a in w.assignments}
        keys |= {d.key for w in WORKSPACES for d in w.decisions}
        self.assertGreaterEqual(len(QUERIES), 50)
        self.assertEqual({q.type for q in QUERIES}, set(QUERY_TYPES))
        self.assertEqual(len({q.id for q in QUERIES}), len(QUERIES))
        for query in QUERIES:
            with self.subTest(query=query.id):
                self.assertLessEqual(set(query.gold), keys)
                self.assertEqual(bool(query.gold), query.type != "negative")
                # Gold stays inside the asking student's workspace.
                self.assertTrue(
                    all(g.startswith(query.workspace + ".") for g in query.gold)
                )

    def test_run_is_deterministic_and_finds_exact_titles(self) -> None:
        """Two runs agree except for latency, and exact-title queries are found."""
        first = evaluate()
        second = evaluate()
        self.assertEqual(
            json.dumps(_without_latency(first)), json.dumps(_without_latency(second))
        )
        self.assertEqual(first["by_type"]["exact"]["recall_at_5"], 1.0)

    def test_run_ignores_sign_in_header_environment(self) -> None:
        """Seeding uses the workspace cookie even if sign-in is enabled."""
        with patch.dict("os.environ", {"DEADLINE_IDENTITY_HEADER": "X-User"}):
            report = evaluate()
        self.assertEqual(report["by_type"]["exact"]["recall_at_5"], 1.0)


class SplitTests(unittest.TestCase):
    """The tune/check split is fixed by query id alone."""

    def test_split_is_deterministic_and_both_halves_are_used(self) -> None:
        """Hash parity gives stable halves, each with positive queries."""
        halves = {q.id: split_of(q.id) for q in QUERIES}
        self.assertEqual(halves, {q.id: split_of(q.id) for q in QUERIES})
        self.assertEqual(set(halves.values()), {"tune", "check"})
        self.assertEqual(split_of("sam-01"), "check")
        self.assertEqual(split_of("sam-02"), "tune")
