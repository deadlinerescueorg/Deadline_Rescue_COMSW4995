"""Score grade-weight extraction and category matching on labelled syllabi.

The fixtures in ``weights.json`` are synthetic syllabi written for this
feature, each with its gold weight table and a few assignment titles with the
category they belong to (or ``null``, meaning "leave unmatched"). They are
separate from the ``bundles.json`` splits, and nothing here is tuned on the
real held-out split.

Two things are scored with the shipped functions of :mod:`intake.weights`:

* **Extraction.** A weight is correct when its (category, percent) equals a
  gold row; categories compare by :func:`intake.weights.key` (case, plural
  and stop words ignored). Precision is correct / extracted and recall is
  correct / gold, over all documents.
* **Matching.** For each gold assignment, the extracted table is asked which
  category the title belongs to (:func:`intake.weights.match_category`).
  Matching precision is correct / predicted (a prediction is any title the
  matcher assigned a category to), recall is correct / gold titles that have a
  category. ``wrong`` counts predictions that differ from the label,
  including any category given to a title labelled ``null``.

Run through ``python -m evaluation.intake.run``, which adds the result to its
report as the ``weights`` block.
"""

import json
from pathlib import Path
from typing import TypedDict

from intake.weights import extract_weights, key, match_category

FIXTURES = Path(__file__).resolve().parent / "weights.json"


class GoldWeight(TypedDict):
    """A labelled grade weight."""

    category: str
    percent: float


class GoldTitle(TypedDict):
    """An assignment title and the category it belongs to (``None``: none)."""

    title: str
    category: str | None


class Fixture(TypedDict):
    """One labelled syllabus."""

    id: int
    layout: str
    document: str
    weights: list[GoldWeight]
    assignments: list[GoldTitle]


class Rate(TypedDict):
    """A ratio reported together with its numerator and denominator."""

    correct: int
    n: int
    percent: float | None


class DocumentScore(TypedDict):
    """Counts for one fixture document."""

    id: int
    layout: str
    gold: int
    extracted: int
    correct: int
    titles: int
    predicted: int
    matched: int


class WeightsReport(TypedDict):
    """The ``weights`` block of the intake evaluation report."""

    documents: int
    gold_weights: int
    extracted_weights: int
    extraction_precision: Rate
    extraction_recall: Rate
    gold_titles: int
    predicted_titles: int
    matching_precision: Rate
    matching_recall: Rate
    wrong_matches: int
    by_document: list[DocumentScore]


def rate(correct: int, n: int) -> Rate:
    """Return ``correct / n`` as a percentage rounded to one decimal place."""
    return {
        "correct": correct,
        "n": n,
        "percent": round(100 * correct / n, 1) if n else None,
    }


def score_document(case: Fixture) -> tuple[DocumentScore, int]:
    """Score one fixture; also return how many predictions were wrong."""
    gold = {(key(w["category"]), float(w["percent"])) for w in case["weights"]}
    found = extract_weights([case["document"]])
    extracted = [(key(w["category"]), w["percent"]) for w in found]
    predicted = matched = wrong = 0
    for title in case["assignments"]:
        guess = match_category(title["title"], found)
        label = title["category"]
        if guess is None:
            continue
        predicted += 1
        if label is not None and key(guess["category"]) == key(label):
            matched += 1
        else:
            wrong += 1
    score: DocumentScore = {
        "id": case["id"],
        "layout": case["layout"],
        "gold": len(gold),
        "extracted": len(extracted),
        "correct": sum(pair in gold for pair in extracted),
        "titles": sum(t["category"] is not None for t in case["assignments"]),
        "predicted": predicted,
        "matched": matched,
    }
    return score, wrong


def evaluate_weights(path: Path = FIXTURES) -> WeightsReport:
    """Score every fixture in ``path`` and aggregate."""
    cases: list[Fixture] = json.loads(path.read_text())
    scores: list[DocumentScore] = []
    wrong = 0
    for case in cases:
        score, bad = score_document(case)
        scores.append(score)
        wrong += bad
    return {
        "documents": len(scores),
        "gold_weights": sum(s["gold"] for s in scores),
        "extracted_weights": sum(s["extracted"] for s in scores),
        "extraction_precision": rate(
            sum(s["correct"] for s in scores), sum(s["extracted"] for s in scores)
        ),
        "extraction_recall": rate(
            sum(s["correct"] for s in scores), sum(s["gold"] for s in scores)
        ),
        "gold_titles": sum(s["titles"] for s in scores),
        "predicted_titles": sum(s["predicted"] for s in scores),
        "matching_precision": rate(
            sum(s["matched"] for s in scores), sum(s["predicted"] for s in scores)
        ),
        "matching_recall": rate(
            sum(s["matched"] for s in scores), sum(s["titles"] for s in scores)
        ),
        "wrong_matches": wrong,
        "by_document": scores,
    }
