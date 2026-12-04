"""Pure ranking metrics for the retrieval evaluation.

A retrieval run produces, per query, a ranked list of record keys and a set of
gold keys. A query with no gold keys is a *negative*: the right answer is to
return nothing, so it is scored only by :func:`false_positive`. Every other
metric is averaged over the queries that have gold keys.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass


def recall_at_k(ranked: Sequence[str], gold: frozenset[str], k: int) -> float:
    """Return the fraction of ``gold`` that appears in the first ``k`` results.

    A query with several gold items (every "stats homework") can reach
    ``recall@1`` of at most ``1 / len(gold)``.

    Raises:
        ValueError: If ``gold`` is empty (a negative has no recall) or ``k < 1``.
    """
    if not gold:
        raise ValueError("recall is undefined for a query with no gold items")
    if k < 1:
        raise ValueError("k must be at least 1")
    return len(gold.intersection(ranked[:k])) / len(gold)


def reciprocal_rank(ranked: Sequence[str], gold: frozenset[str]) -> float:
    """Return ``1 / rank`` of the first gold item in ``ranked``, or 0.0 if absent.

    Raises:
        ValueError: If ``gold`` is empty.
    """
    if not gold:
        raise ValueError("reciprocal rank is undefined for a query with no gold items")
    for position, key in enumerate(ranked, start=1):
        if key in gold:
            return 1 / position
    return 0.0


def false_positive(ranked: Sequence[str], k: int = 5) -> bool:
    """Return True when a negative query got any result in its top ``k``.

    The agent's ``search_memory`` tool keeps the top five, so anything returned
    there reaches the model as if it were a relevant match.
    """
    return len(ranked[:k]) > 0


def percentile(values: Sequence[float], fraction: float) -> float:
    """Return the nearest-rank percentile of ``values`` (``fraction`` in 0..1).

    Raises:
        ValueError: If ``values`` is empty or ``fraction`` is outside 0..1.
    """
    if not values:
        raise ValueError("percentile of an empty sequence")
    if not 0 <= fraction <= 1:
        raise ValueError("fraction must be between 0 and 1")
    ordered = sorted(values)
    return ordered[max(math.ceil(fraction * len(ordered)) - 1, 0)]


@dataclass(frozen=True)
class Scored:
    """One query's outcome: what was returned against what was wanted."""

    ranked: tuple[str, ...]
    gold: frozenset[str]
    latency_ms: float


def summarize(scored: Sequence[Scored]) -> dict[str, float | int | None]:
    """Aggregate a group of queries into the reported metrics.

    Recall and MRR average over queries with gold items and are ``None`` when
    the group has none (a group of only negatives). The false-positive rate
    averages over negatives and is ``None`` when the group has none. Latency is
    over all queries; the ``latency`` key names let ``compare_results`` skip it.
    """
    positives = [s for s in scored if s.gold]
    negatives = [s for s in scored if not s.gold]

    def mean(values: Sequence[float]) -> float | None:
        """Round the mean of ``values``, or None for an empty group."""
        return round(sum(values) / len(values), 4) if values else None

    latencies = [s.latency_ms for s in scored]
    return {
        "queries": len(scored),
        "positive_queries": len(positives),
        "negative_queries": len(negatives),
        "recall_at_1": mean([recall_at_k(s.ranked, s.gold, 1) for s in positives]),
        "recall_at_5": mean([recall_at_k(s.ranked, s.gold, 5) for s in positives]),
        "mrr": mean([reciprocal_rank(s.ranked, s.gold) for s in positives]),
        "false_positive_rate": mean(
            [float(false_positive(s.ranked)) for s in negatives]
        ),
        "latency_ms_mean": round(sum(latencies) / len(latencies), 3)
        if latencies
        else None,
        "latency_ms_p95": round(percentile(latencies, 0.95), 3) if latencies else None,
    }
