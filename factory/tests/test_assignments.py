"""Claim the outbox once and fence old receivers before any adoption of their results."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import dispatch, task
from fastapi.testclient import TestClient
from sqlalchemy import select

from agensh_factory.gitops import git
from agensh_factory.models import Attempt, Event, Task
from agensh_factory.recovery import recover_attempt
from agensh_factory.runner import Fenced, Runner


@pytest.fixture
def worker(settings):
    worker = Runner(settings)
    yield worker
    worker.pool.shutdown()
    worker.engine.dispose()


def test_two_http_assigners_one_owner_and_durable_request(client, project, worker):
    item = task(client, project)

    def race(index):
        other = TestClient(client.app, headers={"x-factory-request": "1"})
        other.cookies.update(client.cookies)
        return dispatch(other, project, item, key=f"assignment-{index}")

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(race, range(2)))
    assert sorted(r.status_code for r in results) == [202, 409]
    command = next(r.json() for r in results if r.is_success)
    assert command["requested_by"] == "operator" and command["request_version"] == item["version"]
    assert command["lease_until"] is None and command["slot"] is None
    again = dispatch(
        client, project, {**item, "version": item["version"] + 5}, key=command["idempotency_key"]
    )
    assert again.status_code == 409
    worker.recover()
    worker.tick()
    for f in worker.futures:
        f.result(timeout=15)
    with worker.sessions() as db:
        row = db.get(Attempt, command["id"])
        assert row.status == "review" and row.lease_until is None and row.slot is None
        [event] = db.scalars(select(Event).where(Event.kind == "session.begin")).all()
        assert event.detail["slot"] == 1 and event.detail["request_version"] == item["version"]
        assert event.detail["generation"] == row.generation


def test_expired_lease_before_receipt_is_not_reassigned(client, project, worker, monkeypatch):
    item = task(client, project)
    cmd = dispatch(client, project, item).json()
    entered, release = threading.Event(), threading.Event()
    execute = worker.execute

    def stall(attempt_id):
        entered.set()
        assert release.wait(10)
        execute(attempt_id)

    monkeypatch.setattr(worker, "execute", stall)
    try:
        worker.tick()
        assert entered.wait(5)
        with worker.sessions.begin() as db:
            row = db.get(Attempt, cmd["id"])
            assert row.slot == 1 and row.lease_until > time.time()
            generation = row.generation
            row.lease_until = time.time() - 1
        with worker.sessions.begin() as db, pytest.raises(Fenced):
            worker.assignment(db, cmd["id"], generation)
        worker.tick()
        with worker.sessions() as db:
            row = db.get(Attempt, cmd["id"])
            assert row.status == "unknown" and row.slot == 1
            assert db.get(Task, item["id"]).status == "blocked"
        assert dispatch(client, project, item, key="another-claim").status_code == 409
    finally:
        release.set()
    for f in worker.futures:
        f.result(timeout=10)
    assert not (worker.settings.data / "attempts" / cmd["id"] / "execution.receipt").exists()
    with worker.sessions.begin() as db:
        recover_attempt(db, worker.settings, cmd["id"], "Confirmed the receiver was never started", True)
        row = db.get(Attempt, cmd["id"])
        assert row.status == "failed" and row.slot is None and row.lease_until is None


@pytest.mark.parametrize("drift", ["version", "lease", "generation"])
def test_superseded_check_result_never_publishes(client, project, worker, monkeypatch, drift):
    item = task(client, project)
    cmd = dispatch(client, project, item).json()
    original = worker.process

    def stale(*args, **kwargs):
        code, log = original(*args, **kwargs)
        with worker.sessions.begin() as db:
            row = db.get(Attempt, cmd["id"])
            if drift == "lease":
                row.lease_until = time.time() - 1
            if drift == "generation":
                row.generation = "other-generation"
            if drift == "version":
                changed = db.get(Task, item["id"])
                changed.version += 1
                changed.status = "blocked"
        return code, log

    monkeypatch.setattr(worker, "process", stale)
    worker.tick()
    for f in worker.futures:
        f.result(timeout=15)
    worker.tick()
    mirror = worker.settings.data / "projects" / project["id"] / "repository.git"
    assert not git(mirror, "branch", "--list", "factory/" + cmd["id"])
    with worker.sessions() as db:
        row = db.get(Attempt, cmd["id"])
        assert row.status == "unknown" and row.head_sha is None
        assert db.get(Task, item["id"]).status == "blocked"
