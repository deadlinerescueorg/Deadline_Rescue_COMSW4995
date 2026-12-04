"""Behaviour of ``search_tasks``: course matching, ranking, stemming and scope."""

import tempfile
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from intake.api import COOKIE_NAME, app, search_tasks

BASE = "/api/intake"
Row = tuple[str, str, str]  # (title, course, excerpt)


def _seed(owner: str, rows: list[Row]) -> dict[str, str]:
    """Confirm ``rows`` for ``owner``; return a map of title to task id."""
    client = TestClient(app, cookies={COOKIE_NAME: owner})
    tasks = [
        {
            "id": str(uuid4()),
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
    return {t["title"]: t["id"] for t in tasks}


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
