"""Owner-controlled setup runs inside a fresh checkout, before metered work."""

import time

import pytest
from conftest import dispatch, task
from test_plans import open_run, project_path
from test_runs import dispatch_run
from test_verification import worker as worker

from agensh_factory.gitops import git
from agensh_factory.models import Attempt, Run
from agensh_factory.scheduler import Admission

PREP = [["python3", "-c", "from pathlib import Path; Path('.git/prepared').write_text('ready')"]]
CHECKS = [["python3", "-c", "from pathlib import Path; assert Path('.git/prepared').read_text()=='ready'"]]


def set_policy(client, project, setup=PREP):
    path = project_path(project) + "/checks"
    return client.put(path, json={"checks": CHECKS, "setup": setup}).raise_for_status().json()


def execute(worker):
    with worker.sessions.begin() as db:
        item = Admission(db, 2).next()
        key = item.id
        worker.generations[key] = item.generation
    worker.execute(key)
    with worker.sessions.begin() as db:
        result = db.get(Attempt, key)
        return result.status, result.error, result.checks, result.native_session


def test_config_saved_once_and_used_by_direct_checks(client, project, worker, repository):
    assert set_policy(client, project)["setup"] == PREP
    dispatch(client, project, task(client, project)).raise_for_status()
    state, error, checks, _ = execute(worker)
    assert state == "review", error
    assert checks[0]["exit_code"] == 0
    assert not (repository / ".git/prepared").exists()


def test_immutable_run_setup_and_explicit_timeout(client, project, worker):
    set_policy(client, project)
    run = open_run(client, project, runtime="checks", timeout=47, duration=480)
    set_policy(client, project, [["false"]])
    assert run["setup"] == PREP and run["timeout"] == 47 and run["duration"] == 480
    dispatch_run(client, project, run, task(client, project)).raise_for_status()
    assert execute(worker)[0] == "review"


@pytest.mark.parametrize(
    "setup",
    [
        [["python3", "-c", "raise SystemExit(19)"]],
        [["python3", "-c", "open('unexpected.txt','w').write('changed')"]],
        [["git", "commit", "--allow-empty", "-m", "unapproved"]],
    ],
)
def test_setup_failure_or_modification_fails_before_spending_tokens(client, project, worker, setup):
    set_policy(client, project, setup)
    run = open_run(client, project, workflow="verified")
    dispatch_run(client, project, run, task(client, project)).raise_for_status()
    status, error, checks, native = execute(worker)
    assert status == "failed" and error.startswith("setup") and not checks and not native


def test_workspace_recommends_only_scoped_lockfiles_on_the_private_revision(client, repository):
    (repository / "package-lock.json").write_text("{}")
    (repository / "backend").mkdir()
    (repository / "backend/uv.lock").write_text("")
    git(repository, "add", "--all")
    git(repository, "commit", "-qm", "Lockfiles")
    p = (
        client.post(
            "/api/projects",
            json=dict(
                name="Dependencies",
                repository=str(repository),
                checks=[["npm", "test"], ["uv", "run", "--project", "backend", "pytest"]],
            ),
        )
        .raise_for_status()
        .json()
    )
    (repository / "uv.lock").write_text("")
    info = client.get(project_path(p) + "/workspace").raise_for_status().json()
    assert not p["setup"] and info["setup_count"] == 0
    assert len(info["suggestions"]) == 2
    assert info["suggestions"][0][:2] == ["npm", "ci"]
    assert info["suggestions"][1] == ["uv", "sync", "--frozen", "--project", "backend"]
    invalid = client.put(project_path(p) + "/checks", json=dict(checks=CHECKS, setup=["npm install"]))
    assert invalid.status_code == 422
    invalid = client.put(project_path(p) + "/checks", json=dict(checks=CHECKS, setup=[["npm", "\x00"]]))
    assert invalid.status_code == 422


def test_per_project_measured_timings_and_no_setup_commands_to_nonowners(client, project, settings):
    from test_auth import member

    path = project_path(project)
    set_policy(client, project)
    samples = client.get(path + "/workspace").raise_for_status().json()
    assert samples["samples"] == 0 and samples["timeout"] >= 1800
    peer = member(client)
    client.put(path + "/members/alice", json={"role": "operator"}).raise_for_status()
    assert "setup" not in peer.get(path).json()
    assert "suggestions" not in peer.get(path + "/workspace").raise_for_status().json()
    assert peer.put(path + "/checks", json=dict(checks=CHECKS, setup=PREP)).status_code == 403
    item = task(client, project)
    now = time.time()
    with client.app.state.sessions.begin() as db:
        for length, status in [(3500, "accepted"), (8, "review"), (49000, "cancelled")]:
            db.add(
                Attempt(
                    project_id=project["id"],
                    task_id=item["id"],
                    runtime="codex",
                    status=status,
                    started_at=now - length,
                    ended_at=now,
                    idempotency_key=str(length),
                )
            )
    learned = client.get(path + "/workspace").json()
    assert learned["samples"] == 2 and 3500 < learned["timeout"] < 12000
    run = (
        client.post(path + "/runs", json={"name": "Auto", "runtime": "codex", "workflow": "integrated"})
        .raise_for_status()
        .json()
    )
    assert run["timeout"] == learned["timeout"] and run["duration"] >= run["timeout"] * 6
    assert "setup" not in peer.get(path + "/runs/" + run["id"]).json()
    with client.app.state.sessions.begin() as db:
        assert db.get(Run, run["id"]).setup == PREP


@pytest.mark.parametrize("policy", ["manual", "integrated", "setup", "recovery", "parallel", "renewed"])
def test_schema_upgrade_keeps_legacy_runs_and_prevents_loss_of_new_policies(
    client, project, settings, worker, policy
):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from agensh_factory.db import migrate
    from agensh_factory.models import Project

    # The migration must work for a database full of legacy runs, and refuse
    # to drop the first column if a newer run or project relies on it.
    run = open_run(
        client,
        project,
        workflow=policy if policy in ("integrated", "parallel") else "manual",
        auto_recover=policy == "recovery",
    )
    if policy == "setup":
        set_policy(client, project)
    config = Config()
    config.set_main_option(
        "script_location", str(settings.agensh_root / "factory/src/agensh_factory/migrations")
    )
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    if policy == "manual":
        command.downgrade(config, "0025")
        with worker.engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0025"
        migrate(settings.database_url)
        migrate(settings.database_url)
    elif policy in ("parallel", "recovery"):
        with pytest.raises(RuntimeError, match="Cannot discard recovery"):
            command.downgrade(config, "0026")
        # The independent 0028 downgrade can succeed before 0027 rejects the next step.
        migrate(settings.database_url)
    elif policy == "renewed":
        with worker.sessions.begin() as db:
            db.get(Run, run["id"]).renewed_at = 1234
        with pytest.raises(RuntimeError, match="Cannot discard the renewal history"):
            command.downgrade(config, "0027")
        migrate(settings.database_url)
    else:
        command.downgrade(config, "0026")
        with pytest.raises(RuntimeError, match="Cannot discard existing workflow history"):
            command.downgrade(config, "0025")
        migrate(settings.database_url)
    with worker.sessions.begin() as db:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0034"
        assert db.get(Run, run["id"]).renewed_at == (1234 if policy == "renewed" else None)
        restored = db.get(Run, run["id"])
        assert restored.auto_recover is (policy == "recovery")
        assert restored.workflow == run["workflow"] and restored.setup is None
        assert restored.checks == run["checks"] and restored.runtime == run["runtime"]
        assert db.get(Project, project["id"]).setup == (PREP if policy == "setup" else None)
