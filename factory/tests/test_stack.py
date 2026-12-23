"""Exercise actual per-run Gitea and its ownership boundary on an opt-in Docker host."""

import json
import os
from types import SimpleNamespace

import pytest
from forge import docker
from test_runs import action, create_run, latest

from agensh_factory.domain import Rejected
from agensh_factory.models import Project, Run
from agensh_factory.runner import Runner


def test_foreign_stack_and_changed_compose_are_rejected(settings, tmp_path, monkeypatch):
    from agensh_factory import stack

    run = SimpleNamespace(id="a" * 32, project_id="b" * 32)
    doc = stack.render(settings, run, "sha256:" + "a" * 64)
    assert "docker.sock" not in json.dumps(doc)
    assert doc["services"]["gitea"]["ports"] == ["127.0.0.1::3000"]
    directory = settings.data / "runs" / run.id
    directory.mkdir(parents=True)
    stack.write_spec(directory, doc)
    (directory / "compose.json").write_text("{}")
    with pytest.raises(Rejected):
        stack.write_spec(directory, doc)
    monkeypatch.setattr(stack, "docker", lambda *a, **kw: "foreign-id\n" if "ls" in a else "{}")
    with pytest.raises(Rejected):
        stack.owned(run)


@pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="requires disposable Docker host")
def test_real_run_prepares_reconciles_and_stops_only_its_own_stack(client, project, settings, repository):
    from agensh_factory import stack

    info = create_run(client, project)
    runner = Runner(settings)
    directory = settings.data / "runs" / info["id"]
    with runner.sessions.begin() as db:
        run = db.get(Run, info["id"])
        run.delivery = "gitea"
        source = db.get(Project, run.project_id)
    before = docker("ps", "-q", "--filter", "name=agensh-factory-mysql")
    try:
        assert action(client, project, info, "start").status_code == 202
        assert not directory.exists()
        runner.tick()
        observed = latest(client, project, info)
        assert observed["state"] == "running", observed["reason"]
        with runner.sessions() as db:
            run = db.get(Run, info["id"])
        assert run.preflight["gitea"]["version"] == "1.22.6"
        auth = json.loads((directory / "owner.json").read_text())
        assert auth["password"] not in json.dumps(observed)
        assert (directory / "owner.json").stat().st_mode & 0o077 == 0
        with stack.connect(settings, run) as forge:
            assert forge.head(source.base_branch) == run.preflight["mirror_sha"]
            assert forge.get("")["private"]
            assert forge.get("")["default_branch"] == source.base_branch
        from agensh_factory.container_stats import observe

        observe(runner.sessions)
        capacity = client.get(f"/api/projects/{project['id']}/capacity?run_id={run.id}").json()
        service = capacity["containers"][0]
        assert service["health"] == "healthy" and service["resources"]["memory_bytes"] > 0
        assert service["resources"]["cpu_percent"] >= 0
        token = stack.container(run)
        action(client, project, observed, "pause")
        runner.tick()
        paused = latest(client, project, info)
        assert paused["state"] == "paused"
        action(client, project, paused, "resume")
        runner.tick()
        ready = latest(client, project, info)
        assert ready["state"] == "running", ready["reason"]
        assert stack.container(run) == token
        action(client, project, ready, "stop")
        runner.tick()
        assert latest(client, project, info)["state"] == "stopped"
        assert not stack.container(run)
        assert (repository / "README.md").read_text() == "baseline\n"
        assert set(before.splitlines()) <= set(docker("ps", "-q").splitlines())
    finally:
        runner.pool.shutdown()
        if (directory / "compose.json").is_file():
            stack.shutdown(settings, run, purge=True)
