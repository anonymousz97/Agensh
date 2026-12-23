import time
from dataclasses import replace
from pathlib import Path

from alembic import command as migration
from alembic.config import Config as AlembicConfig
from conftest import task
from sqlalchemy import text

from agensh_factory.models import Attempt, Run, Task
from agensh_factory.runner import Runner
from agensh_factory.telemetry import record


def create_run(client, project, **extra):
    response = client.post(
        f"/api/projects/{project['id']}/runs",
        json={"name": "Test run", "runtime": "checks", "timeout": 5, **extra},
    )
    assert response.status_code == 201, response.text
    return response.json()


def action(client, project, run, name, key=None):
    return client.post(
        f"/api/projects/{project['id']}/runs/{run['id']}/commands",
        json={
            "action": name,
            "version": run["version"],
            "idempotency_key": key or f"test-command-{name}-{run['version']}",
        },
    )


def latest(client, project, run):
    return next(r for r in client.get(f"/api/projects/{project['id']}/runs").json() if r["id"] == run["id"])


def dispatch_run(client, project, run, item, key="run-assignment-1"):
    return client.post(
        f"/api/projects/{project['id']}/tasks/{item['id']}/dispatch",
        json={
            "version": item["version"],
            "runtime": run["runtime"],
            "run_id": run["id"],
            "idempotency_key": key,
        },
    )


def drain(runner):
    for future in list(runner.futures):
        future.result(timeout=20)


def test_run_commands_are_durable_idempotent_and_observed(client, project, settings):
    run = create_run(client, project)
    runner = Runner(settings)
    try:
        command = action(client, project, run, "start")
        assert command.status_code == 202
        assert command.json()["state"] == "pending"
        assert action(client, project, run, "start").json()["id"] == command.json()["id"]
        assert action(client, project, run, "stop", key="stale-command-key").status_code == 409
        runner.tick()
        run = latest(client, project, run)
        assert run["state"] == "running" and run["started_at"]
        assert action(client, project, run, "pause").status_code == 202
        runner.tick()
        run = latest(client, project, run)
        assert run["state"] == "paused"
        assert action(client, project, run, "resume").status_code == 202
        runner.tick()
        run = latest(client, project, run)
        assert run["state"] == "running"
        assert action(client, project, run, "stop").status_code == 202
        runner.tick()
        assert latest(client, project, run)["state"] == "stopped"
        commands = client.get(f"/api/projects/{project['id']}/runs/{run['id']}/commands").json()
        assert len(commands) == 4 and all(c["state"] == "succeeded" for c in commands)
    finally:
        runner.pool.shutdown()


def test_draft_and_paused_runs_do_not_dispatch_and_run_scope_is_enforced(
    client, project, settings, repository
):
    run = create_run(client, project)
    item = task(client, project)
    attempt = dispatch_run(client, project, run, item).json()
    runner = Runner(settings)
    try:
        runner.tick()
        assert not runner.futures
        assert action(client, project, run, "start").status_code == 202
        runner.tick()
        drain(runner)
        rows = client.get(f"/api/projects/{project['id']}/attempts?run_id={run['id']}").json()
        assert rows[0]["id"] == attempt["id"] and rows[0]["status"] == "review"
        other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
        assert client.get(f"/api/projects/{other['id']}/attempts?run_id={run['id']}").status_code == 409
        assert client.get(f"/api/projects/{other['id']}/usage?run_id={run['id']}").status_code == 409
    finally:
        runner.pool.shutdown()


def test_run_preflight_failure_is_not_running(client, project, settings):
    run = create_run(client, project, runtime="agensh")
    assert action(client, project, run, "start").status_code == 202
    runner = Runner(replace(settings, codex_binary="/not/a/codex-binary"))
    try:
        runner.tick()
        assert latest(client, project, run)["state"] == "failed"
        command = client.get(f"/api/projects/{project['id']}/runs/{run['id']}/commands").json()[0]
        assert command["state"] == "failed" and "not found" in command["error"]
    finally:
        runner.pool.shutdown()


def test_run_worker_cap_and_paused_queue_does_not_starve_others(client, project, settings):
    paused = create_run(client, project)
    active = create_run(client, project, workers=1)
    first, second = task(client, project), task(client, project)
    dispatch_run(client, project, paused, first)
    dispatch_run(client, project, active, second)
    runner = Runner(settings)
    try:
        action(client, project, active, "start")
        runner.tick()
        drain(runner)
        assert (
            client.get(f"/api/projects/{project['id']}/attempts?run_id={paused['id']}").json()[0]["status"]
            == "queued"
        )
        assert (
            client.get(f"/api/projects/{project['id']}/attempts?run_id={active['id']}").json()[0]["status"]
            == "review"
        )
    finally:
        runner.pool.shutdown()


def test_deadline_stop_cancels_queue_and_waits_for_reconciliation(client, project, settings):
    run = create_run(client, project, duration=1)
    runner = Runner(settings)
    try:
        action(client, project, run, "start")
        runner.tick()
        item = task(client, project)
        dispatch_run(client, project, run, item)
        with runner.sessions.begin() as db:
            db.get(Run, run["id"]).started_at = time.time() - 10
        runner.tick()
        runner.tick()
        run = latest(client, project, run)
        assert run["state"] == "stopped" and run["reason"] == "deadline"
        assert (
            client.get(f"/api/projects/{project['id']}/attempts?run_id={run['id']}").json()[0]["status"]
            == "cancelled"
        )
    finally:
        runner.pool.shutdown()


def test_budget_is_scoped_to_run_and_soft_pauses_admission(client, project, settings):
    capped = create_run(client, project, token_limit=100)
    other = create_run(client, project)
    item = task(client, project)
    attempt = dispatch_run(client, project, capped, item).json()
    runner = Runner(settings)
    try:
        action(client, project, capped, "start")
        # A queued attempt can have a late usage record after replay/recovery; exercise this boundary.
        with runner.sessions.begin() as db:
            record(
                db,
                project["id"],
                "capped-usage",
                {"usage": {"input_tokens": 90, "output_tokens": 20}},
                attempt["id"],
            )
        runner.tick()
        run = latest(client, project, capped)
        assert run["state"] == "paused" and run["reason"] == "tokens"
        assert action(client, project, run, "resume").status_code == 409
        assert (
            client.get(f"/api/projects/{project['id']}/usage?run_id={other['id']}").json()["budget_tokens"]
            == 0
        )
        assert (
            client.get(f"/api/projects/{project['id']}/usage?run_id={capped['id']}").json()["budget_tokens"]
            == 110
        )
    finally:
        runner.pool.shutdown()


def test_pause_drains_active_work_before_confirmation(client, project, settings):
    barrier = settings.data / "release"
    run = create_run(client, project, workers=1, timeout=15)
    runner = Runner(settings)
    try:
        with runner.sessions.begin() as db:
            db.get(Run, run["id"]).checks = [
                [
                    "python3",
                    "-c",
                    (
                        "import pathlib,time; p=pathlib.Path(" + repr(str(barrier)) + "); "
                        "\nwhile not p.exists(): time.sleep(.05)"
                    ),
                ]
            ]
        first, second = task(client, project), task(client, project)
        dispatch_run(client, project, run, first, "drain-first")
        dispatch_run(client, project, run, second, "drain-second")
        action(client, project, run, "start")
        runner.tick()
        runner.tick()
        assert len(runner.futures) == 1
        run = latest(client, project, run)
        pause = action(client, project, run, "pause").json()
        runner.tick()
        assert latest(client, project, run)["state"] == "pausing"
        commands = client.get(f"/api/projects/{project['id']}/runs/{run['id']}/commands").json()
        assert next(c for c in commands if c["id"] == pause["id"])["state"] == "pending"
        barrier.touch()
        drain(runner)
        runner.tick()
        run = latest(client, project, run)
        assert run["state"] == "paused"
        rows = client.get(f"/api/projects/{project['id']}/attempts?run_id={run['id']}").json()
        assert sorted(a["status"] for a in rows) == ["queued", "review"]
        action(client, project, run, "resume")
        runner.tick()
        drain(runner)
        assert all(
            a["status"] == "review"
            for a in client.get(f"/api/projects/{project['id']}/attempts?run_id={run['id']}").json()
        )
    finally:
        barrier.touch()
        runner.pool.shutdown()


def test_executor_crash_is_fenced_instead_of_staying_running(client, project, settings, monkeypatch):
    run = create_run(client, project)
    dispatch_run(client, project, run, task(client, project))
    runner = Runner(settings)

    def crash(attempt_id):
        raise RuntimeError("Injected executor failure")

    monkeypatch.setattr(runner, "execute", crash)
    try:
        action(client, project, run, "start")
        runner.tick()
        for future in list(runner.futures):
            assert isinstance(future.exception(timeout=5), RuntimeError)
        runner.tick()
        assert latest(client, project, run)["state"] == "blocked"
        row = client.get(f"/api/projects/{project['id']}/attempts?run_id={run['id']}").json()[0]
        assert row["status"] == "unknown"
        assert client.get(f"/api/projects/{project['id']}/tasks").json()[0]["status"] == "blocked"
    finally:
        runner.pool.shutdown()


def test_stop_does_not_confirm_while_an_attempt_is_unknown(client, project, settings):
    run = create_run(client, project)
    attempt = dispatch_run(client, project, run, task(client, project)).json()
    runner = Runner(settings)
    try:
        with runner.sessions.begin() as db:
            db.get(Attempt, attempt["id"]).status = "unknown"
            db.get(Task, attempt["task_id"]).status = "blocked"
        action(client, project, run, "stop")
        runner.tick()
        assert latest(client, project, run)["state"] == "blocked"
        commands = client.get(f"/api/projects/{project['id']}/runs/{run['id']}/commands").json()
        assert commands[0]["state"] == "unknown"
        with runner.sessions.begin() as db:
            db.get(Attempt, attempt["id"]).status = "cancelled"
        runner.tick()
        assert latest(client, project, run)["state"] == "stopped"
        assert (
            client.get(f"/api/projects/{project['id']}/runs/{run['id']}/commands").json()[0]["state"]
            == "succeeded"
        )
    finally:
        runner.pool.shutdown()


def test_migration_roundtrip_preserves_legacy_attempt(client, project, settings):
    from conftest import dispatch

    from agensh_factory.db import connect

    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    config = AlembicConfig()
    config.set_main_option(
        "script_location", str(Path(__file__).parents[1] / "src/agensh_factory/migrations")
    )
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    migration.downgrade(config, "0001")
    engine, _ = connect(settings.database_url)
    try:
        with engine.connect() as db:
            assert (
                db.scalar(text("SELECT status FROM attempts WHERE id=:id"), {"id": attempt["id"]}) == "queued"
            )
        migration.upgrade(config, "head")
        with engine.connect() as db:
            assert (
                db.scalar(text("SELECT telemetry_offset FROM attempts WHERE id=:id"), {"id": attempt["id"]})
                == 0
            )
            assert (
                db.scalar(text("SELECT title FROM tasks WHERE id=:id"), {"id": item["id"]}) == item["title"]
            )
    finally:
        engine.dispose()
