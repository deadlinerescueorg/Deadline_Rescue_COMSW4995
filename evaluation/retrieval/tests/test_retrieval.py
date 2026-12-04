"""Tests for the retrieval metrics, the labeled data and run determinism."""

import json

import pytest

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
from evaluation.retrieval.run import evaluate


def test_recall_at_k_counts_gold_found_in_prefix() -> None:
    """Recall is the fraction of gold items inside the first k results."""
    gold = frozenset({"a", "b"})
    assert recall_at_k(["x", "a", "b"], gold, 1) == 0.0
    assert recall_at_k(["a", "x", "b"], gold, 1) == 0.5
    assert recall_at_k(["a", "x", "b"], gold, 3) == 1.0
    assert recall_at_k([], gold, 5) == 0.0


def test_recall_rejects_empty_gold_and_bad_k() -> None:
    """Recall is undefined for negatives and for k below one."""
    with pytest.raises(ValueError, match="no gold"):
        recall_at_k(["a"], frozenset(), 1)
    with pytest.raises(ValueError, match="at least 1"):
        recall_at_k(["a"], frozenset({"a"}), 0)


def test_reciprocal_rank_uses_first_gold_item() -> None:
    """The first gold hit sets the rank; a miss scores zero."""
    gold = frozenset({"a", "b"})
    assert reciprocal_rank(["a", "b"], gold) == 1.0
    assert reciprocal_rank(["x", "y", "b", "a"], gold) == pytest.approx(1 / 3)
    assert reciprocal_rank(["x"], gold) == 0.0
    with pytest.raises(ValueError, match="no gold"):
        reciprocal_rank(["a"], frozenset())


def test_false_positive_is_any_result_in_top_k() -> None:
    """A negative query is wrong as soon as anything is returned."""
    assert not false_positive([])
    assert false_positive(["a"])
    assert not false_positive(["a", "b"], k=0)


def test_percentile_is_nearest_rank() -> None:
    """Nearest-rank percentiles pick an observed value."""
    values = [5.0, 1.0, 3.0, 2.0, 4.0]
    assert percentile(values, 0.5) == 3.0
    assert percentile(values, 0.95) == 5.0
    assert percentile(values, 0.0) == 1.0
    with pytest.raises(ValueError, match="empty"):
        percentile([], 0.5)
    with pytest.raises(ValueError, match="between"):
        percentile(values, 1.5)


def test_summarize_separates_positives_and_negatives() -> None:
    """Recall averages over positives and the FP rate over negatives only."""
    hit = Scored(("a",), frozenset({"a"}), 1.0)
    miss = Scored((), frozenset({"b"}), 3.0)
    clean = Scored((), frozenset(), 2.0)
    noisy = Scored(("z",), frozenset(), 2.0)
    summary = summarize([hit, miss, clean, noisy])
    assert summary["positive_queries"] == 2
    assert summary["negative_queries"] == 2
    assert summary["recall_at_1"] == 0.5
    assert summary["mrr"] == 0.5
    assert summary["false_positive_rate"] == 0.5
    assert summary["latency_ms_mean"] == 2.0


def test_summarize_group_without_positives_has_no_recall() -> None:
    """A negatives-only group reports no recall rather than a fake zero."""
    summary = summarize([Scored((), frozenset(), 1.0)])
    assert summary["recall_at_1"] is None
    assert summary["false_positive_rate"] == 0.0


def test_fixture_and_query_shape() -> None:
    """The data meets the stated size and variety bounds, with valid labels."""
    assert 4 <= len(WORKSPACES) <= 6
    for workspace in WORKSPACES:
        assert 8 <= len(workspace.assignments) <= 20
        assert 2 <= len({a.course for a in workspace.assignments}) <= 4
    keys = {a.key for w in WORKSPACES for a in w.assignments}
    keys |= {d.key for w in WORKSPACES for d in w.decisions}
    assert len(QUERIES) >= 50
    assert {q.type for q in QUERIES} == set(QUERY_TYPES)
    assert len({q.id for q in QUERIES}) == len(QUERIES)
    for query in QUERIES:
        assert set(query.gold) <= keys
        assert bool(query.gold) == (query.type != "negative")
        # Gold stays inside the asking student's workspace.
        assert all(g.startswith(query.workspace + ".") for g in query.gold)


def _without_latency(value: object) -> object:
    """Drop wall-clock fields so two runs can be compared exactly."""
    if isinstance(value, dict):
        return {k: _without_latency(v) for k, v in value.items() if "latency" not in k}
    if isinstance(value, list):
        return [_without_latency(v) for v in value]
    return value


def test_run_is_deterministic_and_finds_exact_titles() -> None:
    """Two runs agree except for latency, and exact-title queries are found."""
    first = evaluate()
    second = evaluate()
    assert json.dumps(_without_latency(first)) == json.dumps(_without_latency(second))
    assert first["by_type"]["exact"]["recall_at_5"] == 1.0
