"""Course-code matching: the Columbia section infix is ignored, nothing else."""

import unittest

from intake import lexical
from intake.lexical import same_course

SAME = [
    ("COMS 4995", "COMS W4995"),
    ("coms4995", "COMS W4995"),
    ("COMS W4995", "COMS 4995"),
    ("COMS E6998", "COMS 6998"),
    ("COMS G4995", "COMS 4995"),
    ("COMS BC3159", "coms 3159"),
    ("COMSW4995", "COMS 4995"),
    ("COMS 4118 Operating Systems", "COMS W4118 Operating Systems"),
    ("STAT UN1201", "STAT 1201"),
    ("COMS 4995", "COMS W4995 Applied ML"),
    ("COMS W4995 Applied ML", "coms4995"),
    ("POLS GU4300", "POLS 4300"),
    ("ECON GR6411", "ECON 6411"),
    ("PHYS Q1201", "PHYS 1201"),
    ("CHEM S1403", "CHEM 1403"),
    ("COMS V1004", "COMS 1004"),
    ("COMS F1004", "COMS 1004"),
    ("CS 101", "cs-101"),
    ("", "anything"),
]
DIFFERENT = [
    ("CS 101", "MCS 1010"),
    ("CS 101", "MCS 101"),
    ("COMS 4995", "COMS 4996"),
    ("COMS 4995", "MCOMS 4995"),
    ("COMS 4995", "COMS W49950"),
    ("MATH 1101", "MATH W1102"),
    ("EE 1234", "E 1234"),
    ("CS 101", ""),
    ("BIOE 4000", "BIO 4000"),
    ("BIO 4000", "BIOE 4000 Intro"),
    ("CS 101", "MCS 1010 Intro"),
    ("COMS 4995", "COMS 4996 Applied ML"),
]


class CourseCodeTests(unittest.TestCase):
    """Whole codes are compared, never substrings."""

    def test_same_course_ignores_infix_case_and_punctuation(self) -> None:
        """The same department and number match whatever the section letter."""
        for wanted, course in SAME:
            with self.subTest(wanted=wanted, course=course):
                self.assertTrue(same_course(wanted, course))

    def test_same_course_is_not_a_substring_match(self) -> None:
        """Different departments or numbers never match, even by containment."""
        for wanted, course in DIFFERENT:
            with self.subTest(wanted=wanted, course=course):
                self.assertFalse(same_course(wanted, course))

    def test_query_number_finds_infixed_code_and_back(self) -> None:
        """A bare number or an infixed code is searched as both spellings."""
        (bare,) = lexical.terms("4995")
        self.assertLessEqual(
            {"4995", "w4995", "e4995", "gu4995", "gr4995", "q4995", "un4995"}, set(bare)
        )
        (infixed,) = lexical.terms("W4995")
        self.assertIn("4995", infixed)
        # Shorter numbers and ordinary words are left alone.
        self.assertEqual(lexical.terms("101"), [("101",)])
        self.assertEqual(lexical.terms("week"), [("week",)])
