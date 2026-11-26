"""Persistence contracts for completed work and archived schedules."""

import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from intake.api import Session, app, planning_inputs, save_validated_plan

BASE = "/api/intake"


def test_work_and_versions() -> None:
    """Exercise partial work, retries, conflicts, completion and isolated history."""
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.dict("os.environ", DEADLINE_DB=str(Path(directory) / "workspace.db")),
    ):
        client = TestClient(app)
        draft = client.post(
            BASE + "/parse/text",
            json={"text": "COMS W4995\nLab due Dec 1, 2026 at 2 PM"},
        ).json()[0]
        task = dict(draft, minutes=90)
        assert client.post(
            BASE + "/confirm", json={"timezone": "UTC", "tasks": [task]}
        ).is_success
        owner = client.cookies["dr_workspace"]
        url = BASE + "/tasks/" + task["id"] + "/work"
        body = {"entry_id": str(uuid4()), "minutes": 30}
        for _ in range(2):
            assert client.post(url, json=body).is_success
        assert client.post(url, json=dict(body, minutes=10)).status_code == 409
        assert TestClient(app).post(url, json=body).status_code == 404
        assert (
            client.post(
                url, json=dict(body, entry_id=str(uuid4()), minutes=61)
            ).status_code
            == 409
        )
        assert planning_inputs(owner)["tasks"][0]["minutes"] == 60
        assert client.post(
            url, json=dict(body, entry_id=str(uuid4()), minutes=60)
        ).is_success
        saved = planning_inputs(owner)["tasks"][0]
        assert (saved["minutes"], saved["completed_minutes"]) == (0, 90)
        start = datetime(2026, 11, 29, 17, tzinfo=UTC)
        session = Session(
            task_id=UUID(task["id"]),
            title=task["title"],
            start=start,
            end=start + timedelta(minutes=30),
        )
        key = uuid4()
        assert client.get(
            BASE + "/search", params={"q": "lab Dec", "course": "COMS W4995"}
        ).json() == [task["id"]]
        assert client.get(BASE + "/search", params={"q": "!!!"}).json() == []
        assert TestClient(app).get(BASE + "/search", params={"q": "lab"}).json() == []
        assert (
            client.post(
                BASE + "/confirm",
                json={"timezone": "UTC", "tasks": [dict(task, minutes=1)]},
            ).status_code
            == 409
        )
        version = save_validated_plan(owner, key, [session])
        assert version == save_validated_plan(owner, key, [session])
        with pytest.raises(ValueError, match="different snapshot"):
            save_validated_plan(owner, key, [])
        with pytest.raises(ValueError, match="ordered"):
            save_validated_plan(
                owner, uuid4(), [session.model_copy(update={"end": start})]
            )
        latest = save_validated_plan(owner, uuid4(), [])
        plans = client.get(BASE + "/workspace").json()["plans"]
        assert [p["version"] for p in plans] == [latest, version]
        assert plans[1]["sessions"][0]["title"] == task["title"]
        assert planning_inputs("different workspace")["plans"] == []
