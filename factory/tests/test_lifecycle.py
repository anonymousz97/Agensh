import json
import os
from dataclasses import replace

import pytest
from conftest import dispatch, task
from sqlalchemy import text

from agensh_factory.db import connect, migrate, ready
from agensh_factory.domain import Rejected
from agensh_factory.models import Attempt, Project, Task
from agensh_factory.recovery import recover_attempt
from agensh_factory.runner import Runner


def test_migrate_existing_state_and_readiness(client, project, settings):
    migrate(settings.database_url)
    assert client.get("/api/projects").json()[0]["id"] == project["id"]
    engine, _ = connect(settings.database_url)
    with engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num='unsupported'"))
    assert ready(engine) is False
    engine.dispose()


def test_invalid_commands_are_validation_errors(client, repository):
    for commands in ([[]], [[""]], ["echo unsafe-shell"]):
        response = client.post(
            "/api/projects", json={"name": "Invalid", "repository": str(repository), "checks": commands}
        )
        assert response.status_code == 422


def test_policy_cannot_change_during_active_attempt(client, project):
    item = task(client, project)
    dispatch(client, project, item)
    response = client.put(f"/api/projects/{project['id']}/checks", json={"checks": [["python3", "-V"]]})
    assert response.status_code == 409


def test_review_rejection_allows_new_attempt(client, project, settings):
    item = task(client, project)
    old = dispatch(client, project, item).json()
    runner = Runner(settings)
    runner.tick()
    for future in runner.futures:
        future.result(timeout=15)
    row = client.get(f"/api/projects/{project['id']}/attempts").json()[0]
    result = client.post(
        f"/api/projects/{project['id']}/attempts/{old['id']}/reject",
        json={"head_sha": row["head_sha"], "reason": "Criteria require another change before acceptance"},
    )
    assert result.status_code == 200
    latest = client.get(f"/api/projects/{project['id']}/tasks").json()[0]
    assert latest["status"] == "failed"
    new = dispatch(client, project, latest, key="second-attempt-command").json()
    assert new["id"] != old["id"]
    runner.pool.shutdown()


def test_timeout_terminates_process_group(client, project, settings):
    engine, sessions = connect(settings.database_url)
    with sessions.begin() as db:
        db.get(Project, project["id"]).checks = [["python3", "-c", "import time; time.sleep(30)"]]
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    runner = Runner(replace(settings, timeout=1))
    runner.tick()
    for future in runner.futures:
        future.result(timeout=15)
    row = client.get(f"/api/projects/{project['id']}/attempts").json()[0]
    assert row["status"] == "failed"
    assert "TIMEOUT" in row["error"]
    metadata = json.loads((settings.data / "attempts" / attempt["id"] / "process.json").read_text())
    with pytest.raises(ProcessLookupError):
        os.killpg(metadata["pid"], 0)
    runner.pool.shutdown()
    engine.dispose()


def test_unknown_blocks_admission_until_manual_recovery(client, project, settings):
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    engine, sessions = connect(settings.database_url)
    with sessions.begin() as db:
        db.get(Attempt, attempt["id"]).status = "running"
    runner = Runner(settings)
    runner.recover()
    other = task(client, project)
    dispatch(client, project, other, key="another-attempt-key")
    runner.tick()
    assert not runner.futures
    with sessions.begin() as db:
        with pytest.raises(Rejected):
            recover_attempt(db, settings, attempt["id"], "Inspected stopped process", False)
    with sessions.begin() as db:
        recover_attempt(db, settings, attempt["id"], "Confirmed fixture has no receiver process", True)
    runner.tick()
    for future in runner.futures:
        future.result(timeout=15)
    with sessions() as db:
        assert db.get(Task, other["id"]).status == "review"
    runner.pool.shutdown()
    engine.dispose()
