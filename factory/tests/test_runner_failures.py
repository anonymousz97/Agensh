"""F39a: preserve private diagnostics and fence uncertain process cleanup."""

import errno
import json
import os
import subprocess

import pytest
from conftest import dispatch, task

from agensh_factory import runner
from agensh_factory.domain import Rejected
from agensh_factory.recovery import recover_attempt

CANARY = "runner-private-canary"


@pytest.fixture
def worker(settings):
    instance = runner.Runner(settings)
    try:
        yield instance
    finally:
        instance.pool.shutdown()
        instance.engine.dispose()


def run_check(worker, client, project):
    response = dispatch(client, project, task(client, project))
    assert response.status_code == 202
    worker.tick()
    (future,) = worker.futures
    future.result(timeout=15)
    return worker.settings.data / "attempts" / response.json()["id"]


def assert_private_failure(directory, phase, client, project):
    path = directory / "failure.json"
    diagnostic = json.loads(path.read_text())
    assert diagnostic["phase"] == phase
    assert "PermissionError" in diagnostic["traceback"]
    assert path.stat().st_mode & 0o077 == 0
    for collection in ("attempts", "events"):
        response = client.get(f"/api/projects/{project['id']}/{collection}")
        assert response.status_code == 200
        assert CANARY not in response.text and "Traceback (" not in response.text


def test_unconfirmed_group_cleanup_blocks_retry_and_recovery(worker, client, project, monkeypatch):
    def deny_group_signal(pid, sig):
        raise PermissionError(errno.EPERM, f"token={CANARY}")

    monkeypatch.setattr(os, "killpg", deny_group_signal)
    directory = run_check(worker, client, project)
    # A real check exited successfully. Its exit alone says nothing about descendants.
    assert (directory / "check-0.log").read_text().strip() == "checked"
    prefix = f"/api/projects/{project['id']}"
    (attempt,) = client.get(prefix + "/attempts").json()
    assert attempt["status"] == "unknown"
    (item,) = client.get(prefix + "/tasks").json()
    assert item["status"] == "blocked"
    assert dispatch(client, project, item, key="retry-while-uncertain").status_code == 409
    with worker.sessions.begin() as db, pytest.raises(Rejected, match="process group"):
        recover_attempt(db, worker.settings, attempt["id"], "Cannot inspect the group", True)
    assert client.get(prefix + "/attempts").json()[0]["status"] == "unknown"
    assert_private_failure(directory, "cleanup", client, project)


@pytest.mark.parametrize("phase", ["commit", "check-0"])
def test_known_failure_records_the_boundary_without_leaking_details(
    worker, client, project, monkeypatch, phase
):
    if phase == "commit":
        git = runner.git

        def commit_denied(path, operation, *args, **kwargs):
            if operation == "add":
                (path / "README.md").write_text("New revision awaiting checks\n")
            if operation == "commit":
                raise PermissionError(errno.EPERM, f"token={CANARY}")
            return git(path, operation, *args, **kwargs)

        monkeypatch.setattr(runner, "git", commit_denied)
    else:
        popen = subprocess.Popen

        def launch_denied(args, *values, **kwargs):
            if args == project["checks"][0]:
                raise PermissionError(errno.EPERM, f"token={CANARY}")
            return popen(args, *values, **kwargs)

        monkeypatch.setattr(subprocess, "Popen", launch_denied)

    directory = run_check(worker, client, project)
    (attempt,) = client.get(f"/api/projects/{project['id']}/attempts").json()
    assert attempt["status"] == "failed"
    assert_private_failure(directory, phase, client, project)
