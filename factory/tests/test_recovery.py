"""Faults at real transaction, command, collector and subprocess boundaries."""

import threading

import pytest
from conftest import dispatch, task
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from agensh_factory import runner
from agensh_factory.models import Attempt, Event

CANARY = "private-arguments-must-not-leak"


def disconnected():
    return OperationalError(
        "UPDATE hidden", {"secret": CANARY}, Exception(CANARY), connection_invalidated=True
    )


@pytest.fixture
def worker(settings):
    instance = runner.Runner(settings)
    try:
        yield instance
    finally:
        instance.stopping.set()
        instance.pool.shutdown()
        instance.engine.dispose()


def test_claim_commit_ack_lost_is_fenced_on_next_tick(worker, client, project, monkeypatch):
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    dialect = worker.engine.dialect
    commit = dialect.do_commit

    def lost(connection):
        commit(connection)
        raise disconnected()

    with monkeypatch.context() as scoped:
        scoped.setattr(dialect, "do_commit", lost)
        with pytest.raises(OperationalError):
            worker.tick(controls=False)
    assert not worker.futures
    worker.tick(controls=False)
    with worker.sessions() as db:
        row = db.get(Attempt, attempt["id"])
        assert row.status == "unknown" and row.slot and row.received_at is None
        assert not list(db.scalars(select(Event).where(Event.kind == "attempt.received")))
    assert dispatch(client, project, item).json()["id"] == attempt["id"]


def test_executor_error_after_receipt_does_not_leak_sql_or_release_slot(worker, client, project, monkeypatch):
    attempt = dispatch(client, project, task(client, project)).json()

    def fault(*args, **kwargs):
        raise disconnected()

    monkeypatch.setattr(runner, "workspace", fault)
    worker.tick(controls=False)
    (future,) = worker.futures
    future.result(timeout=10)
    worker.tick(controls=False)
    path = "/api/projects/" + project["id"]
    for collection in ("/attempts", "/events"):
        assert CANARY not in client.get(path + collection).text
    row = client.get(path + "/attempts/" + attempt["id"]).json()
    assert row["status"] == "unknown" and row["slot"] == 1


def test_supervisor_survives_failed_background_jobs_and_heartbeat(
    worker, client, project, monkeypatch, caplog
):
    attempt = dispatch(client, project, task(client, project)).json()
    calls = []
    failed = threading.Event()
    original = worker.controls
    tick = worker.tick

    def interrupted():
        calls.append("controller")
        if not failed.is_set():
            failed.set()
            raise disconnected()
        return original()

    def probe(*args):
        calls.append("observing")
        raise RuntimeError(CANARY)

    def heartbeat(**kwargs):
        calls.append("tick")
        if calls.count("tick") == 1:
            raise disconnected()
        tick(**kwargs)
        if calls.count("tick") >= 4:
            worker.stopping.set()

    monkeypatch.setattr(runner, "observe_containers", probe)
    monkeypatch.setattr(runner, "check_next", probe)
    monkeypatch.setattr(worker, "controls", interrupted)
    monkeypatch.setattr(worker, "tick", heartbeat)
    worker.run()
    assert calls.count("controller") >= 2 and calls.count("observing") >= 2
    assert CANARY not in caplog.text
    path = f"/api/projects/{project['id']}/attempts/{attempt['id']}"
    assert client.get(path).json()["status"] == "review"


def test_request_failure_responds_without_db_details(client, project, monkeypatch):
    from agensh_factory import api

    path = f"/api/projects/{project['id']}/usage"

    def unavailable(*args, **kwargs):
        raise disconnected()

    with monkeypatch.context() as error:
        error.setattr(api, "get_project", unavailable)
        response = client.get(path)
        assert response.status_code == 503
        assert CANARY not in response.text and "UPDATE" not in response.text
    assert client.get(path).status_code == 200


def test_transaction_must_commit_before_dispatch_ack(client, project, monkeypatch):
    from fastapi.testclient import TestClient

    item = task(client, project)
    requests = TestClient(client.app, headers={"x-factory-request": "1"}, raise_server_exceptions=False)
    requests.cookies.update(client.cookies)
    with client.app.state.sessions() as db:
        dialect = db.get_bind().dialect

    def refuse(connection):
        raise disconnected()

    with monkeypatch.context() as context:
        context.setattr(dialect, "do_commit", refuse)
        refused = dispatch(requests, project, item)
        assert refused.status_code == 503, refused.status_code
        assert CANARY not in refused.text
    assert client.get("/api/projects/" + project["id"] + "/attempts").json() == []
    accepted = dispatch(client, project, item)
    assert accepted.status_code == 202
    assert dispatch(client, project, item).json()["id"] == accepted.json()["id"]
