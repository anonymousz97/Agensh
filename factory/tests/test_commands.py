"""The durable dispatch command and delivery review have independent outcomes."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import dispatch, task
from fastapi.testclient import TestClient
from sqlalchemy import select

from agensh_factory.models import Attempt, Event
from agensh_factory.runner import Runner


@pytest.fixture
def runner(settings):
    worker = Runner(settings)
    yield worker
    worker.pool.shutdown()
    worker.engine.dispose()


def test_dispatch_receipt_durable_across_restart_and_review(client, project, runner, repository):
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    assert dispatch(client, project, item).json()["id"] == attempt["id"]
    path = "/api/projects/" + project["id"] + "/attempts/" + attempt["id"]
    pending = client.get(path)
    assert pending.status_code == 200
    command = pending.json()["command"]
    assert command["id"] == attempt["id"] and command["state"] == "pending" and command["actor"] == "operator"
    assert command["version"] == item["version"] and not command["received_at"]
    runner.recover()
    runner.tick()
    for f in runner.futures:
        f.result(timeout=20)
    row = client.get(path).json()
    assert row["status"] == "review" and row["command"]["state"] == "succeeded"
    assert row["command"]["received_at"] >= row["started_at"]
    assert row["command"]["generation"] == row["generation"] and row["command"]["slot"] == 1
    other = client.post("/api/projects", json={"name": "other", "repository": str(repository)}).json()
    assert client.get(path.replace(project["id"], other["id"])).status_code == 409
    assert client.post(
        path + "/reject", json={"head_sha": row["head_sha"], "reason": "Request revision"}
    ).is_success
    assert client.get(path).json()["command"]["state"] == "succeeded"
    with runner.sessions() as db:
        assert len(db.scalars(select(Attempt)).all()) == 1
        events = db.scalars(select(Event).where(Event.attempt_id == attempt["id"])).all()
        assert all("idempotency_key" not in e.detail for e in events)
        assert any(e.kind == "attempt.queued" and e.detail["command_id"] == attempt["id"] for e in events)


def test_concurrent_cancel_retries_have_one_audit_outcome(client, project, runner):
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    path = "/api/projects/" + project["id"] + "/attempts/" + attempt["id"]

    def cancel(index):
        other = TestClient(client.app, headers={"x-factory-request": "1"})
        other.cookies.update(client.cookies)
        return other.post(path + "/cancel", json={})

    with ThreadPoolExecutor(2) as pool:
        assert all(r.is_success for r in pool.map(cancel, range(2)))
    with runner.sessions() as db:
        assert len(db.scalars(select(Event).where(Event.kind == "attempt.cancel_requested")).all()) == 1
    assert client.get(path).json()["command"]["cancel_requested"]
    runner.tick()
    assert client.post(path + "/cancel", json={}).is_success
    assert client.get(path).json()["command"]["state"] == "cancelled"
    assert not runner.futures
