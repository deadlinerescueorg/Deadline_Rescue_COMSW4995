"""Suggest which drafts are exams or quizzes, from their titles (advice only).

An exam's study time is planned as spaced review over several days (see
``scheduling.spacing``), so the review screen offers to mark a draft as an
exam when its title says so: "Midterm", "Final exam", "Quiz 3", "Test 2",
"Prelim"; in Spanish "Examen final", "Parcial 2", "Quiz 3", "Prueba 3". The
suggestion is a ``kind_suggestion`` beside the draft; the
draft's own ``kind`` stays ``"assignment"`` until the student accepts it,
exactly like a priority suggested from grade weights (``intake.weights``).
"""

import re
from collections.abc import Sequence

from .documents import Candidate, KindAdvice

# Words that name an exam or quiz. "Test" needs a number ("Test 2"), since
# alone it often names other work ("test cases", "unit test"); so does the
# Spanish "prueba", which alone is "proof" or "trial" ("prueba de concepto").
EXAM_WORDS = re.compile(
    r"\b(?:mid-?terms?|exams?|examination|quiz(?:zes)?|prelims?|test\s*#?\s*\d+"
    r"|ex[aá]men(?:es)?|parcial(?:es)?|prueba\s*#?\s*\d+)\b",
    re.IGNORECASE,
)


def suggest_kind(title: str) -> KindAdvice | None:
    """Return an exam suggestion when the title names an exam or quiz."""
    match = EXAM_WORDS.search(title)
    if match is None:
        return None
    return {"kind": "exam", "word": match.group(0)}


def annotate_kinds(drafts: Sequence[Candidate]) -> None:
    """Attach a ``kind_suggestion`` to each draft whose title names an exam.

    A draft's own ``kind`` is never changed here; one without a kind is
    given ``"assignment"``.
    """
    for draft in drafts:
        draft.setdefault("kind", "assignment")
        suggestion = suggest_kind(draft["title"])
        if suggestion is not None:
            draft["kind_suggestion"] = suggestion
