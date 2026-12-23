"""Real CLI round trips across newly initialized, distinct data directories."""

import json
import subprocess
from dataclasses import replace

import pytest
from conftest import dispatch, task
from fastapi.testclient import TestClient
from process_host import Host
from test_runs import action, create_run, dispatch_run

from agensh_factory.api import create_app
from agensh_factory.auth import create_account
from agensh_factory.db import connect, migrate
from agensh_factory.gitops import resolve
from agensh_factory.models import Membership
from agensh_factory.runner import Runner
from agensh_factory.telemetry import record


def command(host, *args, fail=False):
    completed = subprocess.run(
        [*host.exe, *map(str, args)], env=host.env, capture_output=True, text=True, timeout=60
    )
    if fail:
        assert completed.returncode, completed.stdout
    else:
        assert completed.returncode == 0, completed.stderr[-600:]
    return completed.stdout + completed.stderr


def new_sqlite(settings, root):
    root.mkdir()
    result = replace(
        settings,
        data=root,
        database_url="sqlite:///" + str(root / "fresh.db"),
        signing_key="new-secret-for-fixture",
    )
    migrate(result.database_url)
    return result


def seed(source, repository):
    with TestClient(create_app(source), headers={"x-factory-request": "1"}) as client:
        assert (
            client.post(
                "/api/login", json={"username": "operator", "password": "test-password-123"}
            ).status_code
            == 200
        )
        project = client.post(
            "/api/projects",
            json={
                "name": "Portable",
                "repository": str(repository),
                "checks": [["python3", "-c", "print('portable-check')"]],
            },
        ).json()
        root = "/api/projects/" + project["id"]
        attempt = dispatch(client, project, task(client, project)).json()
        worker = Runner(source)
        try:
            worker.tick()
            (future,) = worker.futures
            future.result(10)
        finally:
            worker.pool.shutdown()
            worker.engine.dispose()
        sha = resolve(repository, "HEAD")
        assert client.post(
            f"{root}/attempts/{attempt['id']}/accept", json={"head_sha": sha, "reason": "Verified on source"}
        ).is_success
        run = create_run(client, project)
        waiting = dispatch_run(client, project, run, task(client, project)).json()
        assert action(client, project, run, "start").is_success
        with client.app.state.sessions.begin() as db:
            record(
                db,
                project["id"],
                "portable",
                {"usage": {"input_tokens": 40, "output_tokens": 2}},
                attempt["id"],
            )
            create_account(db, source, "member", "old-secret-member")
            db.add(Membership(username="member", project_id=project["id"], role="viewer"))
        return project["id"], attempt["id"], waiting["id"], run["id"]


@pytest.mark.parametrize("reverse", [False, True])
def test_cli_drill(settings, repository, tmp_path, reverse):
    if reverse and settings.database_url.startswith("sqlite"):
        pytest.skip("Reverse is for the MySQL to SQLite transfer")
    temporary = new_sqlite(settings, tmp_path / "other")
    source, target = (settings, temporary) if reverse else (temporary, settings)
    previous = Host(source)
    destination = Host(target)
    pid, done, pending, run = seed(source, repository)
    archive = tmp_path / "archive"
    command(previous, "backup", archive)
    manifest = json.loads((archive / "manifest.json").read_text())
    key = manifest["id"]
    assert key in command(destination, "verify-backup", archive)
    assert key in command(destination, "restore", archive)
    command(destination, "restore", archive, fail=True)
    assert "Read-only" in command(destination, "worker", fail=True)
    root = "/api/projects/" + pid
    with destination.api() as (_, web):
        assert web.get("/api/system").json()["restore_id"] == key
        assert web.get(root + "/progress").json()["accepted"] == 1
        assert web.get(root + "/usage").json()["total_tokens"] == 42
        assert web.get(root + "/git").json()["base_sha"] == resolve(repository, "HEAD")
        assert web.get(root + "/attempts/" + pending).json()["status"] == "unknown"
        evidence = root + "/attempts/" + done + "/evidence"
        check = web.get(evidence).json()["checks"][0]
        assert check["state"] == "available"
        assert "portable-check" in web.get(evidence + "/" + check["id"]).text
        assert web.get(root + "/runs/" + run).json()["state"] == "stopped"
        assert web.post(root + "/tasks", json={"title": "Held", "criteria": "Read only"}).status_code == 409
        assert (
            web.post("/api/login", json={"username": "member", "password": "old-secret-member"}).status_code
            == 401
        )
    command(
        destination,
        "reconcile-restore",
        key,
        "--confirm-old-host-stopped",
        "--confirm-publications-reviewed",
        "--reason",
        "Verified source run was not started",
    )
    with destination.api() as (_, web):
        state = web.get("/api/system").json()
        assert not state["restore_id"] and state["paused"]
        assert web.get(root + "/attempts/" + pending).json()["status"] == "cancelled"
        assert web.get(root + "/progress").json()["accepted"] == 1
        assert web.put("/api/system", json={"paused": False, "token_limit": 0}).is_success
    worker = Runner(target)
    try:
        worker.recover()
        worker.tick()
        assert not worker.futures
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()


def test_bad_bundle_cannot_change_fresh_target(settings, tmp_path, repository):
    from agensh_factory.backup import backup, descriptor
    from agensh_factory.domain import Rejected
    from agensh_factory.restore import restore

    source = new_sqlite(settings, tmp_path / "source-db")
    pid, *_ = seed(source, repository)
    archive = tmp_path / "bad"
    old, original = connect(source.database_url)
    engine, sessions = connect(settings.database_url)
    try:
        doc = backup(source, original, archive)
        bundle = archive / (pid + ".bundle")
        bundle.write_bytes(b"not a repository")
        doc["projects"][pid].update(descriptor(bundle))
        (archive / "manifest.json").write_text(json.dumps(doc))
        with pytest.raises(Rejected):
            restore(settings, sessions, archive)
        from agensh_factory.models import Control, Project

        with sessions() as db:
            assert db.get(Project, pid) is None and not db.get(Control, 1).restore_id
        assert not (settings.data / "projects").exists()
    finally:
        engine.dispose()
        old.dispose()
