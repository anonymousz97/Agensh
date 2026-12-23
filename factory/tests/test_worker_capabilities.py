"""Only fresh worker-side observations authorize new direct Codex assignments."""

import os
import time
from dataclasses import replace

import pytest
from conftest import dispatch, task

from agensh_factory.models import Control, WorkerSnapshot
from agensh_factory.runner import Runner


def test_direct_dispatch_requires_worker_not_api_installation(client, project, settings):
    item = task(client, project)
    assert client.get("/api/system").json()["codex_available"] is None
    assert dispatch(client, project, item, runtime="codex").status_code == 409
    runner = Runner(replace(settings, codex_binary="/missing/private/path"))
    try:
        runner.tick()
        runner.observe_harness()
        current = client.get("/api/system").json()
        assert current["runner_online"] and current["codex_available"] is False
        assert "/missing/private/path" not in str(current)
        assert dispatch(client, project, item, runtime="codex").status_code == 409
        # Persisted worker observation only. No execution of this queued assignment.
        with runner.sessions.begin() as db:
            observation = db.get(WorkerSnapshot, 3)
            observation.samples = {"codex": True, "version": "codex-cli 0.180.0"}
        assert client.get("/api/system").json()["codex_available"] is True
        first = dispatch(client, project, item, runtime="codex")
        assert first.status_code == 202
        with runner.sessions.begin() as db:
            db.get(WorkerSnapshot, 3).observed_at = time.time() - 150
        assert client.get("/api/system").json()["codex_available"] is None
        assert dispatch(client, project, item, runtime="codex").json()["id"] == first.json()["id"]
        with runner.sessions.begin() as db:
            db.get(WorkerSnapshot, 3).observed_at = time.time()
            db.get(Control, 1).runner_heartbeat = time.time() - 60
        assert client.get("/api/system").json()["codex_available"] is None
        assert dispatch(client, project, task(client, project), runtime="codex").status_code == 409
    finally:
        runner.pool.shutdown()
        runner.engine.dispose()


@pytest.mark.skipif(
    os.getenv("FACTORY_TEST_CODEX_LOGIN") != "1", reason="requires an authenticated Codex CLI"
)
def test_logged_in_runner_even_without_api_binary(settings, client, monkeypatch):
    runner = Runner(settings)
    try:
        runner.tick()
        runner.observe_harness()
        monkeypatch.setattr("shutil.which", lambda *args: None)
        report = client.get("/api/system").json()
        assert report["codex_available"] is True
        assert report["codex_version"].startswith("codex-cli ")
    finally:
        runner.pool.shutdown()
        runner.engine.dispose()
