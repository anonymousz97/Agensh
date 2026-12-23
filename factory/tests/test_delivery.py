"""Real Git source sync exercises both paths of the strict PR pipeline without model spend."""

import os
from contextlib import contextmanager

import pytest
from conftest import dispatch, task
from test_runs import action, create_run, latest

from agensh_factory.gitops import git, resolve
from agensh_factory.models import Run
from agensh_factory.runner import Runner


def base(project):
    return f"/api/projects/{project['id']}"


def test_strict_project_has_no_direct_dispatch_bypass(client, repository):
    created = client.post(
        "/api/projects",
        json={
            "name": "Strict",
            "repository": str(repository),
            "checks": [["python3", "-V"]],
            "require_pr": True,
        },
    )
    assert created.status_code == 201
    project = created.json()
    assert dispatch(client, project, task(client, project)).status_code == 409
    denied = client.post(base(project) + "/runs", json={"name": "Local", "delivery": "local"})
    assert denied.status_code == 409


def change(repository, message):
    (repository / "README.md").write_text(message + "\n")
    git(repository, "add", ".")
    git(repository, "commit", "-qm", message)
    return resolve(repository, "HEAD")


def sync(client, project, run, key="sync-delivery-0001"):
    snapshot = client.get(base(project) + "/source").json()
    data = dict(
        base_sha=snapshot["base_sha"],
        source_sha=snapshot["source_sha"],
        run_id=run["id"],
        idempotency_key=key,
    )
    response = client.post(base(project) + "/sync", json=data)
    assert response.status_code == 202, response.text
    return response.json()


@contextmanager
def service(client, project, settings, **values):
    from agensh_factory.stack import shutdown

    run = create_run(client, project, delivery="gitea", timeout=values.pop("timeout", 30), **values)
    runner = Runner(settings)
    try:
        assert action(client, project, run, "start").status_code == 202
        runner.tick()
        ready = latest(client, project, run)
        assert ready["state"] == "running", ready["reason"]
        yield runner, ready
    finally:
        runner.pool.shutdown()
        with runner.sessions() as db:
            row = db.get(Run, run["id"])
        shutdown(settings, row, purge=True)
        runner.engine.dispose()


def execute(runner):
    runner.tick()
    for f in list(runner.futures):
        f.result(timeout=120)
    runner.tick()


@pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="needs Docker")
def test_positive_and_negative_pr_gate(client, project, settings, repository):
    from agensh_factory import stack
    from agensh_factory.models import Delivery

    root = base(project)
    command = ["python3", "-c", "from pathlib import Path;assert 'bad' not in Path('README.md').read_text()"]
    assert client.put(root + "/checks", json={"checks": [command]}).status_code == 200
    with service(client, project, settings) as (runner, run):
        for message, expected in (("bad", "failed"), ("better", "review")):
            sha = change(repository, message)
            queued = sync(client, project, run, key="sync-delivery-" + message)
            execute(runner)
            detail = client.get(root + "/attempts/" + queued["id"]).json()
            assert detail["status"] == expected, detail["error"]
            assert detail["head_sha"] == sha and detail["checks"][0]["source"] == "docker"
            with runner.sessions() as db:
                delivery = db.get(Delivery, queued["id"])
                current = db.get(Run, run["id"])
                assert delivery.state == ("blocked" if message == "bad" else "review")
                assert delivery.issue and delivery.pull and delivery.base_checks[0]["exit_code"] == 0
                assert delivery.base_checks[0]["head_sha"] == detail["base_sha"]
            with stack.connect(settings, current) as repo:
                assert repo.head("main") == detail["base_sha"]
                assert repo.get(f"/pulls/{delivery.pull}")["head"]["sha"] == sha
                assert repo.get(f"/issues/{delivery.issue}")["state"] == "open"
            response = client.post(
                root + "/attempts/" + queued["id"] + "/accept",
                json={"head_sha": sha, "reason": "Cannot self-approve a strict delivery"},
            )
            assert response.status_code == 409
            assert client.get(root + "/progress").json()["accepted"] == 0
