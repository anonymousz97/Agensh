"""Offline maintenance must never race an API or a worker serving this host."""

import pytest
from conftest import dispatch, task
from fastapi.testclient import TestClient
from sqlalchemy import select

from agensh_factory.api import create_app
from agensh_factory.domain import Rejected
from agensh_factory.models import Attempt, Control
from agensh_factory.runner import Runner


def test_hold_is_durable_and_blocks_both_api_and_worker(settings, client, project):
    cmd = dispatch(client, project, task(client, project)).json()
    sessions = client.app.state.sessions
    with sessions.begin() as db:
        db.get(Control, 1).restore_id = "e" * 32
    with TestClient(create_app(settings), headers={"x-factory-request": "1"}) as fresh:
        assert (
            fresh.post(
                "/api/login", json={"username": "operator", "password": "test-password-123"}
            ).status_code
            == 200
        )
        assert fresh.get("/api/system").json()["restore_id"] == "e" * 32
        assert fresh.get("/api/projects").json()[0]["id"] == project["id"]
        assert fresh.put("/api/system", json={"paused": False, "token_limit": 0}).status_code == 409
        assert (
            fresh.post(
                f"/api/projects/{project['id']}/tasks", json={"title": "Held", "criteria": "No writes"}
            ).status_code
            == 409
        )
        assert fresh.post("/api/logout", json={}).is_success
    worker = Runner(settings)
    try:
        for operation in (worker.tick, worker.recover):
            with pytest.raises(Rejected, match="restore"):
                operation()
        assert not worker.futures
        with sessions() as db:
            assert db.scalar(select(Attempt).where(Attempt.id == cmd["id"])).status == "queued"
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()


def test_maintenance_excludes_live_services_and_other_maintenance(settings):
    from agensh_factory.maintenance import access

    with TestClient(create_app(settings)), access(settings):
        with pytest.raises(Rejected), access(settings, exclusive=True):
            pytest.fail("API still owns shared access")
    with access(settings, exclusive=True):
        with pytest.raises(Rejected), access(settings, exclusive=True):
            pytest.fail("A maintenance operation is in progress")
        with pytest.raises(Rejected), TestClient(create_app(settings)):
            pytest.fail("Maintenance must exclude services")
        with pytest.raises(Rejected):
            Runner(settings).run()
    with access(settings, exclusive=True):
        pass


def test_cli_refuses_writes_during_maintenance_or_restore(settings):
    from process_host import Host

    from agensh_factory.db import connect
    from agensh_factory.maintenance import access

    host = Host(settings)
    with access(settings, exclusive=True):
        result = host.recover("a" * 32)
        assert result.returncode != 0 and "data directory in use" in result.stderr
    engine, sessions = connect(settings.database_url)
    try:
        with sessions.begin() as db:
            db.get(Control, 1).restore_id = "a" * 32
        result = host.recover("b" * 32)
        assert result.returncode != 0 and "Read-only after restore" in result.stderr
    finally:
        engine.dispose()
