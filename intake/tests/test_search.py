"""Behaviour of ``search_tasks``: course matching, ranking, stemming and scope."""

import tempfile
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from intake import lexical
from intake.api import COOKIE_NAME, app, search_tasks

BASE = "/api/intake"
Row = tuple[str, str, str]  # (title, course, excerpt)


def _seed(owner: str, rows: list[Row]) -> dict[str, str]:
    """Confirm ``rows`` for ``owner``; return a map of title to task id."""
    client = TestClient(app, cookies={COOKIE_NAME: owner})
    keys = {title: str(uuid4()) for title, _, _ in rows}
    tasks = [
        {
            "id": keys[title],
            "title": title,
            "course": course,
            "due": f"2027-03-{i + 1:02d}T23:59:00",
            "minutes": 60,
            "priority": "normal",
            "source": "syllabus.pdf",
            "page": 1,
            "excerpt": excerpt,
        }
        for i, (title, course, excerpt) in enumerate(rows)
    ]
    response = client.post(BASE + "/confirm", json={"timezone": "UTC", "tasks": tasks})
    assert response.is_success, response.text
    return keys


@pytest.fixture
def ids() -> Iterator[dict[str, str]]:
    """A temp database holding one student's small workspace (owner ``own``)."""
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.dict(
            "os.environ",
            DEADLINE_DB=str(Path(directory) / "w.db"),
            DEADLINE_IDENTITY_HEADER="",
        ),
    ):
        yield _seed(
            "o" * 43,
            [
                ("Homework 1", "COMS W4118 Operating Systems", "Fork and exec."),
                ("Homework 2", "STAT UN1201 Statistics", "Histograms of survey data."),
                ("Midterm Exam", "COMS W4118 Operating Systems", "Scheduling, memory."),
                ("Problem Set 3", "MATH UN1102 Calculus II", "Series and limits."),
                ("Pre-lab Questions", "BIOL UN1500 Biology", "Read the protocol."),
                (
                    "Indexing Benchmark",
                    "COMS W4111 Databases",
                    "Compare B-tree indexes.",
                ),
            ],
        )


OWNER = "o" * 43


def test_course_name_is_indexed(ids: dict[str, str]) -> None:
    """A query naming only the course finds that course's assignments."""
    found = search_tasks(OWNER, "operating systems")
    assert set(found) == {ids["Homework 1"], ids["Midterm Exam"]}


def test_partial_match_is_enough(ids: dict[str, str]) -> None:
    """A filler word absent from the record no longer empties the result."""
    assert search_tasks(OWNER, "Indexing Benchmark for my lab") == [
        ids["Indexing Benchmark"]
    ]


def test_more_matching_words_rank_first(ids: dict[str, str]) -> None:
    """Records matching more of the query outrank those matching one word."""
    found = search_tasks(OWNER, "homework survey")
    assert found[0] == ids["Homework 2"]
    assert found[1] == ids["Homework 1"]


@pytest.mark.usefixtures("ids")
def test_unrelated_and_filler_only_queries_stay_empty() -> None:
    """The coverage floor and stopwords keep nonsense queries from matching."""
    assert search_tasks(OWNER, "tax return deadline") == []
    assert search_tasks(OWNER, "organic chemistry") == []
    assert search_tasks(OWNER, "the my about") == []
    assert search_tasks(OWNER, "!!!") == []


@pytest.mark.usefixtures("ids")
def test_one_weak_word_among_many_is_below_the_floor() -> None:
    """Matching one of four content words is not a result."""
    assert search_tasks(OWNER, "homework taxes visa passport") == []


@pytest.mark.usefixtures("ids")
def test_other_owners_data_is_never_returned() -> None:
    """Search is scoped to the caller; a second student's rows stay hidden."""
    other = "p" * 43
    theirs = _seed(other, [("Homework 9", "COMS W4118 Operating Systems", "Secret.")])
    assert theirs["Homework 9"] not in search_tasks(OWNER, "operating systems")
    assert search_tasks(OWNER, "secret") == []
    assert search_tasks(other, "operating systems") == [theirs["Homework 9"]]
    assert search_tasks("q" * 43, "operating systems") == []


def test_stemming_matches_word_forms(ids: dict[str, str]) -> None:
    """Plural and -ing forms match: 'indexes' finds 'Indexing', 'index' finds both."""
    assert search_tasks(OWNER, "indexes") == [ids["Indexing Benchmark"]]
    assert search_tasks(OWNER, "benchmarks") == [ids["Indexing Benchmark"]]
    assert search_tasks(OWNER, "schedule") == [ids["Midterm Exam"]]


def test_aliases_expand_student_abbreviations(ids: dict[str, str]) -> None:
    """Common abbreviations match the words they stand for."""
    assert search_tasks(OWNER, "pset 3") == [ids["Problem Set 3"]]
    assert search_tasks(OWNER, "PS3 calc") == [ids["Problem Set 3"]]
    assert search_tasks(OWNER, "hw 2")[0] == ids["Homework 2"]
    assert search_tasks(OWNER, "HW2 stats")[0] == ids["Homework 2"]
    assert search_tasks(OWNER, "OS midterm")[0] == ids["Midterm Exam"]
    assert search_tasks(OWNER, "prelab") == [ids["Pre-lab Questions"]]
    assert search_tasks(OWNER, "biol prelab") == [ids["Pre-lab Questions"]]


def test_alias_split_keeps_course_codes_searchable(ids: dict[str, str]) -> None:
    """A letters-plus-digits token is still matched whole (course codes)."""
    assert set(search_tasks(OWNER, "w4118")) == {ids["Homework 1"], ids["Midterm Exam"]}


@pytest.mark.usefixtures("ids")
def test_aliases_do_not_fire_on_ordinary_words() -> None:
    """Only whole alias tokens expand; 'post' or 'ostrich' do not become 'OS'."""
    assert search_tasks(OWNER, "ostrich") == []
    assert search_tasks(OWNER, "hwy") == []


def test_single_typo_in_a_long_word_is_corrected(ids: dict[str, str]) -> None:
    """One substituted, dropped, added or swapped letter still finds the word."""
    for typo in ("Benchmrak", "Benchmrk", "Benchmmark", "Benchmork"):
        assert search_tasks(OWNER, typo) == [ids["Indexing Benchmark"]], typo


@pytest.mark.usefixtures("ids")
def test_typo_correction_stays_conservative() -> None:
    """Two edits, a wrong first letter or a short word are not corrected."""
    assert search_tasks(OWNER, "Bnchmrk") == []
    assert search_tasks(OWNER, "Bonchmrak") == []
    assert search_tasks(OWNER, "enchmark") == []
    assert search_tasks(OWNER, "Exms") == []


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("virtual", "vritual", True),
        ("memory", "memry", True),
        ("memory", "memoory", True),
        ("memory", "mxmory", True),
        ("memory", "memory", False),
        ("memory", "mmroey", False),
        ("memory", "mem", False),
    ],
)
def test_within_one_edit(a: str, b: str, expected: bool) -> None:
    """Exactly one insertion, deletion, substitution or adjacent swap."""
    assert lexical.within_one_edit(a, b) is expected


def test_typo_correction_splits_underscored_titles() -> None:
    """Words joined by underscores are separate words for typo correction."""
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.dict(
            "os.environ",
            DEADLINE_DB=str(Path(directory) / "w.db"),
            DEADLINE_IDENTITY_HEADER="",
        ),
    ):
        ids = _seed("u" * 43, [("Indexing_Benchmark", "COMS W4111", "Report.")])
        assert search_tasks("u" * 43, "Benchmrak") == [ids["Indexing_Benchmark"]]


def test_bare_course_number_finds_infixed_code(ids: dict[str, str]) -> None:
    """A code without its section letter finds COMS W4118 work, not W4111."""
    assert set(search_tasks(OWNER, "coms 4118")) >= {
        ids["Homework 1"],
        ids["Midterm Exam"],
    }
    assert ids["Indexing Benchmark"] not in search_tasks(OWNER, "4118")


def test_course_filter_ignores_section_letter(ids: dict[str, str]) -> None:
    """The course filter accepts the code without or with the infix."""
    found = search_tasks(OWNER, "homework", "COMS 4118 Operating Systems")
    assert found == [ids["Homework 1"]]
