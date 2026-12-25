import json
import time
from pathlib import Path

import pytest
from conftest import task
from sqlalchemy import select
from test_budget_admission import root, set_limit, status
from test_runs import action, create_run, dispatch_run, drain, latest

from agensh_factory.models import Attempt, Event, Run
from agensh_factory.runner import Runner
from agensh_factory.telemetry import record


@pytest.fixture
def runner(settings):
    worker = Runner(settings)
    try:
        yield worker
    finally:
        worker.stopping.set()
        worker.pool.shutdown()
        worker.engine.dispose()


def usage(db, attempt):
    record(
        db,
        attempt["project_id"],
        "cross-limit",
        {"usage": {"input_tokens": 100, "output_tokens": 12}},
        attempt["id"],
    )


def grant(client, project, run, amount, **opts):
    return client.put(
        root(project) + "/runs/" + run["id"] + "/budget",
        json={"version": run["version"], "reason": "approved test increment", "token_limit": amount, **opts},
    )


def test_resume_requires_owner_decision_and_fresh_version(client, project, runner):
    run = create_run(client, project, token_limit=100)
    queued = dispatch_run(client, project, run, task(client, project)).json()
    action(client, project, run, "start")
    with runner.sessions.begin() as db:
        usage(db, queued)
    runner.tick()
    paused = latest(client, project, run)
    assert paused["state"] == "paused"
    assert grant(client, project, run, 300).status_code == 409
    assert grant(client, project, paused, 0).status_code == 409
    assert grant(client, project, paused, 110).status_code == 409
    assert grant(client, project, paused, 200, reason=" ").status_code == 422
    assert grant(client, project, paused, 300).status_code == 200
    assert grant(client, project, paused, 500).status_code == 409
    runner.tick()
    approved = latest(client, project, run)
    assert approved["state"] == "paused" and approved["version"] == paused["version"] + 1
    assert action(client, project, paused, "resume").status_code == 409
    assert action(client, project, approved, "resume").status_code == 202
    runner.tick()
    drain(runner)
    with runner.sessions() as db:
        assert db.get(Attempt, queued["id"]).status == "review"
        audit = db.scalars(select(Event).where(Event.kind == "run.budget_increased")).one()
        assert audit.detail["previous_limit"] == 100 and audit.detail["token_limit"] == 300
        assert audit.actor == "operator" and audit.detail["reason"] == "approved test increment"
    assert status(client, project, run)["run"]["used"] == 112


def test_owner_can_explicitly_remove_only_a_paused_run_limit(client, project, runner):
    run = create_run(client, project, token_limit=100)
    queued = dispatch_run(client, project, run, task(client, project)).json()
    assert grant(client, project, run, 0, remove_limit=True).status_code == 409
    assert action(client, project, run, "start").status_code == 202
    with runner.sessions.begin() as db:
        usage(db, queued)
    runner.tick()
    paused = latest(client, project, run)
    assert paused["state"] == "paused" and paused["reason"] == "tokens"
    assert grant(client, project, run, 0, remove_limit=True).status_code == 409
    assert grant(client, project, paused, 0, remove_limit="true").status_code == 422
    assert grant(client, project, paused, 0, remove_limit=True, reason=" ").status_code == 422
    assert grant(client, project, paused, 200, remove_limit=True).status_code == 409
    assert (
        grant(client, project, paused, 0, remove_limit=True, reason="Owner removed run cap").status_code
        == 200
    )
    approved = latest(client, project, run)
    assert approved["token_limit"] == 0 and approved["state"] == approved["desired_state"] == "paused"
    assert approved["version"] == paused["version"] + 1
    assert grant(client, project, approved, 0, remove_limit=True).status_code == 409
    assert grant(client, project, approved, 200).status_code == 409
    assert action(client, project, paused, "resume").status_code == 409
    report = status(client, project, approved)["run"]
    assert report["limit"] == 0 and report["used"] == 112 and report["warning"] is None
    assert action(client, project, approved, "resume").status_code == 202
    runner.tick()
    drain(runner)
    with runner.sessions() as db:
        assert db.get(Attempt, queued["id"]).status == "review"
        audit = db.scalars(select(Event).where(Event.kind == "run.budget_limit_removed")).one()
        assert audit.actor == "operator" and audit.project_id == project["id"]
        assert audit.detail == {
            "run_id": run["id"],
            "version": approved["version"],
            "previous_limit": 100,
            "token_limit": 0,
            "reason": "Owner removed run cap",
        }


def test_removing_run_limit_does_not_clear_project_budget(client, project, runner):
    assert set_limit(client, project, token_limit=100, reservation_tokens=0).status_code == 200
    run = create_run(client, project, token_limit=100)
    queued = dispatch_run(client, project, run, task(client, project)).json()
    assert action(client, project, run, "start").status_code == 202
    with runner.sessions.begin() as db:
        usage(db, queued)
    runner.tick()
    paused = latest(client, project, run)
    assert grant(client, project, paused, 0, remove_limit=True).status_code == 200
    assert status(client, project, run)["project"]["limit"] == 100
    assert action(client, project, latest(client, project, run), "resume").status_code == 409


def test_stop_waits_for_process_and_keeps_uncommitted_work(client, project, runner, settings):
    run = create_run(client, project, token_limit=100, on_exhaustion="stop", timeout=30)
    with runner.sessions.begin() as db:
        db.get(Run, run["id"]).checks = [
            [
                "python3",
                "-c",
                "from pathlib import Path;import time;Path('wip.txt').write_text('unfinished');time.sleep(29)",
            ]
        ]
    active = dispatch_run(client, project, run, task(client, project)).json()
    queued = dispatch_run(client, project, run, task(client, project)).json()
    action(client, project, run, "start")
    runner.tick()
    until = time.monotonic() + 12
    while time.monotonic() < until:
        with runner.sessions() as db:
            path = db.get(Attempt, active["id"]).workspace
        if path and (Path(path) / "wip.txt").exists():
            break
        time.sleep(0.05)
    else:
        pytest.fail("The real check did not start")
    with runner.sessions.begin() as db:
        usage(db, active)
    runner.tick()
    current = latest(client, project, run)
    assert (
        current["state"] == "stopping"
        and current["desired_state"] == "stopped"
        and current["reason"] == "tokens"
    )
    drain(runner)
    runner.tick()
    assert latest(client, project, run)["state"] == "stopped"
    assert (Path(path) / "wip.txt").read_text() == "unfinished"
    assert (
        json.loads((settings.data / "attempts" / active["id"] / "failure.json").read_text())["phase"]
        == "check-0"
    )
    with runner.sessions() as db:
        for attempt in (active, queued):
            row = db.get(Attempt, attempt["id"])
            assert row.status == "cancelled" and row.slot is None and not row.head_sha
            assert db.scalar(
                select(Event).where(Event.kind == "budget.stop_requested", Event.attempt_id == row.id)
            )
    assert action(client, project, latest(client, project, run), "resume").status_code == 409


def test_project_cap_blocks_resume_until_all_scopes_allow_it(client, project, runner):
    assert set_limit(client, project, token_limit=100, reservation_tokens=0).status_code == 200
    run = create_run(client, project, token_limit=500)
    queued = dispatch_run(client, project, run, task(client, project)).json()
    action(client, project, run, "start")
    with runner.sessions.begin() as db:
        usage(db, queued)
    runner.tick()
    paused = latest(client, project, run)
    assert paused["state"] == "paused" and paused["reason"] == "project_tokens"
    assert action(client, project, paused, "resume").status_code == 409
    assert set_limit(client, project, version=1, token_limit=500, reservation_tokens=0).status_code == 200
    assert action(client, project, paused, "resume").status_code == 202
    runner.tick()
    drain(runner)
    assert latest(client, project, run)["state"] == "running"


def test_grant_and_factory_spend_protected_from_operator(client, project):
    from test_auth import member

    peer = member(client)
    run = create_run(client, project, token_limit=100)
    path = root(project)
    assert client.put(path + "/members/alice", json={"role": "operator"}).status_code == 200
    assert grant(peer, project, run, 7500).status_code == 403
    assert grant(peer, project, run, 0, remove_limit=True).status_code == 403
    assert set_limit(peer, project).status_code == 403
    assert set(status(peer, project)["factory"]) == {"limit", "warning"}
    assert client.put(path + "/members/alice", json={"role": "viewer"}).status_code == 200
    assert grant(peer, project, run, 0, remove_limit=True).status_code == 403
    assert set_limit(peer, project).status_code == 403
    assert "used" in status(peer, project)["project"]
    assert client.delete(path + "/members/alice").status_code == 200
    assert peer.get(path + "/budget").status_code == 403
