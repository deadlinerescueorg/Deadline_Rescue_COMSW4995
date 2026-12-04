"""Course-code matching: the Columbia section infix is ignored, nothing else."""

import pytest

from intake import lexical
from intake.lexical import same_course


@pytest.mark.parametrize(
    ("wanted", "course"),
    [
        ("COMS 4995", "COMS W4995"),
        ("coms4995", "COMS W4995"),
        ("COMS W4995", "COMS 4995"),
        ("COMS E6998", "COMS 6998"),
        ("COMS G4995", "COMS 4995"),
        ("COMS BC3159", "coms 3159"),
        ("COMSW4995", "COMS 4995"),
        ("COMS 4118 Operating Systems", "COMS W4118 Operating Systems"),
        ("STAT UN1201", "STAT 1201"),
        ("CS 101", "cs-101"),
        ("", "anything"),
    ],
)
def test_same_course_ignores_infix_case_and_punctuation(
    wanted: str, course: str
) -> None:
    """The same department and number match whatever the section letter."""
    assert same_course(wanted, course)


@pytest.mark.parametrize(
    ("wanted", "course"),
    [
        ("CS 101", "MCS 1010"),
        ("CS 101", "MCS 101"),
        ("COMS 4995", "COMS 4996"),
        ("COMS 4995", "MCOMS 4995"),
        ("COMS 4995", "COMS W49950"),
        ("MATH 1101", "MATH W1102"),
        ("EE 1234", "E 1234"),
        ("CS 101", ""),
        ("BIOE 4000", "BIO 4000"),
    ],
)
def test_same_course_is_not_a_substring_match(wanted: str, course: str) -> None:
    """Different departments or numbers never match, even by containment."""
    assert not same_course(wanted, course)


def test_query_number_finds_infixed_code_and_back() -> None:
    """A bare number or an infixed code is searched as both spellings."""
    (bare,) = lexical.terms("4995")
    assert {"4995", "w4995", "e4995", "g4995", "bc4995", "un4995"} <= set(bare)
    (infixed,) = lexical.terms("W4995")
    assert "4995" in infixed
    # Shorter numbers and ordinary words are left alone.
    assert lexical.terms("101") == [("101",)]
    assert lexical.terms("week") == [("week",)]
