"""Exam suggestions from draft titles: advice that never changes a draft's kind."""

import unittest

from intake.documents import extract
from intake.kinds import annotate_kinds, suggest_kind


class SuggestKindTests(unittest.TestCase):
    """Titles that name an exam or quiz get a suggestion; others do not."""

    def test_exam_titles(self) -> None:
        """Midterms, exams, quizzes, numbered tests and prelims are exams."""
        for title, word in (
            ("Midterm", "Midterm"),
            ("Mid-term review", "Mid-term"),
            ("Final exam", "exam"),
            ("Quiz 3", "Quiz"),
            ("Test 2 (chapters 4-6)", "Test 2"),
            ("Prelim 1", "Prelim"),
        ):
            with self.subTest(title=title):
                self.assertEqual(suggest_kind(title), {"kind": "exam", "word": word})

    def test_other_titles(self) -> None:
        """Projects, problem sets and unit tests are not."""
        for title in ("Problem Set 4", "Final project", "Write unit tests", "Essay"):
            with self.subTest(title=title):
                self.assertIsNone(suggest_kind(title))

    def test_extracted_drafts_keep_their_kind(self) -> None:
        """Extraction suggests an exam but leaves the draft an assignment."""
        text = "Midterm exam due December 10, 2026 at 5 PM\n"
        drafts = extract([text], "syllabus.txt", "America/New_York")
        annotate_kinds(drafts)
        self.assertTrue(drafts)
        for draft in drafts:
            self.assertEqual(draft.get("kind"), "assignment")
        self.assertEqual(
            drafts[0].get("kind_suggestion"), {"kind": "exam", "word": "Midterm"}
        )


if __name__ == "__main__":
    unittest.main()
