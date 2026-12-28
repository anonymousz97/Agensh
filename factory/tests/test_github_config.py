"""GitHub publishing is an explicit, server-owned capability of a single project."""

import pytest
from alembic import command
from alembic.config import Config
from test_auth import member
from test_delivery import base
from test_runs import create_run

from agensh_factory.models import Event, Run

CONFIG = dict(repo="demo/widgets", remote="origin", draft_pr=True, required_checks=["unit"])


def test_opt_in_is_admin_only_and_pinned_to_run(client, project, settings):
    path = base(project)
    other = member(client)
    client.put(path + "/members/alice", json={"role": "owner"}).raise_for_status()
    params = dict(name="No default", delivery="github", runtime="checks")
    assert client.post(path + "/runs", json=params).status_code == 409
    assert other.put(path + "/github", json={"config": CONFIG}).status_code == 403
    assert client.put(path + "/github", json={"config": CONFIG}).status_code == 200
    assert client.get(path).json()["github_config"] == CONFIG
    row = create_run(other, project, delivery="github")
    assert row["github_config"] == {**CONFIG, "base_branch": "main"}
    assert client.post(path + "/runs", json={**params, "github_config": CONFIG}).status_code == 422
    assert client.put(path + "/github", json={"config": None}).status_code == 409
    client.put(path + "/github", json={"previous": CONFIG, "config": None}).raise_for_status()
    assert client.post(path + "/runs", json=params).status_code == 409
    with client.app.state.sessions() as db:
        assert db.get(Run, row["id"]).github_config == row["github_config"]
        assert db.query(Event).filter_by(kind="github.configured").count() == 2
    config = Config()
    config.set_main_option(
        "script_location", str(settings.agensh_root / "factory/src/agensh_factory/migrations")
    )
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    with pytest.raises(RuntimeError, match="GitHub"):
        command.downgrade(config, "0028")


def test_only_supported_github_targets_can_be_enabled(client, project):
    path = base(project) + "/github"
    for invalid in [
        {"remote": "-evil"},
        {"remote": "origin\nother"},
        {"repo": "team/repo.git"},
        {"repo": "https://github.com/x/r"},
        {"repo": "team/.."},
        {"repo": "owner/repo?ref"},
        {"repo": "a/.git"},
        {"repo": "demo/../b"},
        {"required_checks": [""]},
        {"required_checks": ["bad\nname"]},
        {"merge_mode": "factory_merge"},
        {"token": "secret-input"},
    ]:
        response = client.put(path, json={"config": {**CONFIG, **invalid}})
        assert response.status_code == 422, invalid
        assert "secret-input" not in response.text
    assert client.get(base(project)).json()["github_config"] is None


def test_strict_project_accepts_opted_in_github_but_never_local(client, repository):
    project = (
        client.post(
            "/api/projects",
            json=dict(
                name="GitHub protected",
                repository=str(repository),
                checks=[["python3", "-V"]],
                require_pr=True,
            ),
        )
        .raise_for_status()
        .json()
    )
    path = base(project)
    client.put(path + "/github", json={"config": CONFIG}).raise_for_status()
    assert create_run(client, project, delivery="github")["delivery"] == "github"
    assert client.post(path + "/runs", json={"name": "Local"}).status_code == 409


def test_worker_does_not_forward_github_or_ssh_credentials(client, project, settings, monkeypatch):
    from conftest import dispatch, task
    from test_delivery import execute
    from test_integration import detail

    from agensh_factory.runner import Runner

    for key in ("GH_TOKEN", "GITHUB_TOKEN", "SSH_AUTH_SOCK", "GH_ENTERPRISE_TOKEN"):
        monkeypatch.setenv(key, "private-fixture")
    cmd = "import os; assert 'private-fixture' not in os.environ.values()"
    client.put(base(project) + "/checks", json={"checks": [["python3", "-c", cmd]]}).raise_for_status()
    queued = dispatch(client, project, task(client, project)).raise_for_status().json()
    worker = Runner(settings)
    try:
        execute(worker)
        assert detail(client, project, queued)["status"] == "review"
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()
