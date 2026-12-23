import json
import threading
import time
from dataclasses import replace

from test_runs import action, create_run, latest

from agensh_factory.models import Run
from agensh_factory.runner import Runner


def commands(client, project, run):
    return client.get(f"/api/projects/{project['id']}/runs/{run['id']}/commands").json()


def test_check_only_then_start_revalidates(client, project, settings):
    run = create_run(client, project)
    first = action(client, project, run, "preflight")
    assert first.status_code == 202
    assert latest(client, project, run)["preflight"] is None
    runner = Runner(settings)
    runner.tick()
    checked = latest(client, project, run)
    assert checked["state"] == "draft" and checked["preflight"]["ok"]
    assert not checked["started_at"] and commands(client, project, run)[0]["state"] == "succeeded"
    directory = settings.data / "runs" / run["id"]
    assert not directory.exists()
    assert action(client, project, checked, "start").status_code == 202
    runner.settings = replace(settings, repository_root=settings.data)
    runner.tick()
    failed = latest(client, project, run)
    assert failed["state"] == "failed" and not failed["preflight"]["ok"]
    assert action(client, project, failed, "start", key="retry-start-after-failure").status_code == 202
    runner.settings = settings
    runner.tick()
    ready = latest(client, project, run)
    assert ready["state"] == "running" and ready["checkpoint"]["phase"] == "ready"
    config = json.loads((directory / "policy.json").read_text())
    assert config["project_id"] == project["id"] and config["checks"] == project["checks"]
    assert "prepare_token" not in ready
    runner.pool.shutdown()


def test_prepare_side_effects_hold_no_database_locks_and_stop_wins(client, project, settings, monkeypatch):
    from agensh_factory import prepare

    entered = threading.Event()
    complete = threading.Event()
    calls = []
    real = prepare.probe

    def delayed(*args):
        calls.append(1)
        entered.set()
        assert complete.wait(12)
        return real(*args)

    monkeypatch.setattr(prepare, "probe", delayed)
    run = create_run(client, project)
    assert action(client, project, run, "start").status_code == 202
    runner = Runner(settings)
    thread = threading.Thread(target=runner.tick)
    thread.start()
    try:
        assert entered.wait(5)
        runner2 = Runner(settings)
        runner2.tick()
        runner2.pool.shutdown()
        assert calls == [1]
        pending = latest(client, project, run)
        assert pending["state"] == "starting" and pending["checkpoint"]["phase"] == "preflight"
        assert action(client, project, pending, "stop").status_code == 202
    finally:
        complete.set()
        thread.join(timeout=10)
    runner.tick()
    stopped = latest(client, project, run)
    assert stopped["state"] == "stopped" and not stopped["started_at"]
    assert {c["action"]: c["state"] for c in commands(client, project, run)} == {
        "stop": "succeeded",
        "start": "failed",
    }
    runner.pool.shutdown()


def test_expired_prepare_lease_reclaimed_without_duplicate_directory(client, project, settings):
    run = create_run(client, project)
    runner = Runner(settings)
    action(client, project, run, "start")
    with runner.sessions.begin() as db:
        row = db.get(Run, run["id"])
        row.prepare_token = "lost"
        row.prepare_until = time.time() + 30
    runner.tick()
    assert latest(client, project, run)["state"] == "starting"
    with runner.sessions.begin() as db:
        db.get(Run, run["id"]).prepare_until = time.time() - 1
    runner.tick()
    assert latest(client, project, run)["state"] == "running"
    runner.pool.shutdown()


def test_crash_after_render_cannot_report_ready(client, project, settings, monkeypatch):
    import pytest

    from agensh_factory import prepare

    run = create_run(client, project)
    runner = Runner(settings)
    action(client, project, run, "start")

    def crash(*args):
        raise SystemExit("injected stop")

    with monkeypatch.context() as m:
        m.setattr(prepare, "policy", crash)
        with pytest.raises(SystemExit):
            runner.tick()
    assert latest(client, project, run)["state"] == "starting"
    assert commands(client, project, run)[0]["state"] == "pending"
    runner.tick()
    assert latest(client, project, run)["state"] == "running"
    runner.pool.shutdown()


def test_zero_grace_interrupts_active_but_preserves_queued_tasks(client, project, settings):
    from conftest import task
    from test_runs import dispatch_run, drain

    run = create_run(client, project, grace_seconds=0)
    runner = Runner(settings)
    with runner.sessions.begin() as db:
        db.get(Run, run["id"]).checks = [["python3", "-c", "import time;time.sleep(12)"]]
    for i in range(2):
        dispatch_run(client, project, run, task(client, project), "attempt-pause-" + str(i))
    action(client, project, run, "start")
    runner.tick()
    running = latest(client, project, run)
    assert action(client, project, running, "pause").status_code == 202
    runner.tick()
    drain(runner)
    runner.tick()
    paused = latest(client, project, run)
    assert paused["state"] == "paused" and paused["checkpoint"]["phase"] == "paused"
    rows = client.get(f"/api/projects/{project['id']}/attempts?run_id={run['id']}").json()
    assert sorted(a["status"] for a in rows) == ["cancelled", "queued"]
    runner.pool.shutdown()


def test_resolve_host_alias_but_reject_redirect_inside_runs(client, project, settings, tmp_path):
    alias = tmp_path / "trusted-parent-alias"
    alias.symlink_to(settings.data, target_is_directory=True)
    runner = Runner(replace(settings, data=alias))
    run = create_run(client, project)
    action(client, project, run, "start")
    runner.tick()
    assert latest(client, project, run)["state"] == "running"
    other = create_run(client, project)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (settings.data / "runs" / other["id"]).symlink_to(elsewhere, target_is_directory=True)
    action(client, project, other, "start")
    runner.tick()
    assert latest(client, project, other)["state"] == "failed"
    assert not list(elsewhere.iterdir())
    runner.pool.shutdown()
