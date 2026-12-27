"""Check the granted branch at the last boundary before starting a paid session."""

from dataclasses import replace

import pytest
from conftest import task
from sqlalchemy import select
from test_runs import create_run, dispatch_run, drain

from agensh_factory import assignment, preparation
from agensh_factory.gitops import git
from agensh_factory.models import Attempt, Run, Task, Usage
from agensh_factory.runner import Runner


def enqueue_agent(client, project):
    run = create_run(client, project, runtime="codex")
    with client.app.state.sessions.begin() as db:
        row = db.get(Run, run["id"])
        row.state = row.desired_state = "running"
    return dispatch_run(client, project, run, task(client, project)).raise_for_status().json()


@pytest.mark.parametrize("drift", ["branch", "detached", "revision", "missing"])
def test_checkout_drift_after_setup_stops_before_provider(client, settings, project, monkeypatch, drift):
    record = enqueue_agent(client, project)
    original = preparation.prepare
    started = []

    def drift_after_setup(runner, run, row, project, path, **options):
        original(runner, run, row, project, path, **options)
        if drift == "branch":
            git(path, "checkout", "-qb", "factory/" + row.generation)
        elif drift == "detached":
            git(path, "checkout", "-q", "--detach")
        elif drift == "revision":
            git(path, "commit", "--allow-empty", "-qm", "unexpected")
        else:
            (path / ".git").rename(path / "saved-git")

    def forbid_process(*args, **kwargs):
        started.append(True)
        raise AssertionError("No agent may receive this checkout")

    worker = Runner(replace(settings, codex_binary=str(settings.data / "absent")))
    monkeypatch.setattr(preparation, "prepare", drift_after_setup)
    monkeypatch.setattr(worker, "process", forbid_process)
    try:
        worker.tick(controls=False)
        drain(worker)
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()
    assert not started
    with client.app.state.sessions() as db:
        row = db.get(Attempt, record["id"])
        assert row.status == "failed" and row.error.startswith("checkout:")
        assert row.slot is None and not row.native_session and not row.head_sha
        assert not db.scalar(select(Usage.id))


def test_pinned_checkout_and_current_branch_are_authoritative(settings, client, project, repository):
    record = enqueue_agent(client, project)
    path = settings.data / "attempts" / record["id"] / "work"
    path.parent.mkdir(parents=True)
    git(path.parent, "clone", "-q", "--no-local", str(repository), str(path))
    branch = "factory/" + record["id"]
    git(path, "checkout", "-qb", branch)
    git(
        path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "--allow-empty",
        "-qm",
        "tested tip",
    )
    tip = git(path, "rev-parse", "HEAD")
    assert tip != git(repository, "rev-parse", "HEAD")
    assignment.verify_checkout(settings, record["id"], path, tip)
    with pytest.raises(ValueError, match="checkout"):
        assignment.verify_checkout(settings, "e" * 32, path, tip)
    with client.app.state.sessions() as db:
        row = db.get(Attempt, record["id"])
        row.generation, row.slot = "a" * 32, 1
        prompt = assignment.instructions(settings, row, db.get(Task, row.task_id))
        assert "branch=" + branch in prompt
        assert "runner verified" in prompt and "without asking" in prompt
        assert "confirmed mismatch" in prompt and str(path) not in prompt
