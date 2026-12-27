"""A confirmed timeout can be renewed by the owner without restarting a plan or resetting charges."""

import time

import pytest
from sqlalchemy import select
from test_auth import member
from test_runs import action, create_run, latest
from test_verification import worker as worker

from agensh_factory import repairs, runs
from agensh_factory.models import Attempt, Project, Run, RunCommand


def expired(worker, client, project):
    run = create_run(client, project, duration=600)
    with worker.sessions.begin() as db:
        row = db.get(Run, run["id"])
        row.state = row.desired_state = "running"
        row.started_at = time.time() - row.duration - 60
        db.flush()
        runs.reconcile(db, worker.settings)
        db.flush()
        assert row.state == "stopped" and row.reason == "deadline"
        assert not repairs.run_open(row)
    return latest(client, project, run)


def test_operator_cannot_renew_expired_run(client, project, worker):
    run = expired(worker, client, project)
    peer = member(client)
    client.put(f"/api/projects/{project['id']}/members/alice", json={"role": "operator"}).raise_for_status()
    assert action(peer, project, run, "renew").status_code == 403
    assert latest(client, project, run)["state"] == "stopped"


def test_renew_expired_run_requires_new_preflight_preserves_history(client, project, worker):
    before = expired(worker, client, project)
    for operation in ("resume", "start"):
        assert action(client, project, before, operation).status_code == 409
    response = action(client, project, before, "renew")
    assert response.status_code == 202, response.text
    key = response.json()["id"]
    assert action(client, project, before, "renew").json()["id"] == key
    assert action(client, project, before, "renew", "competing-owner").status_code == 409
    pending = latest(client, project, before)
    assert pending["state"] == "starting" and pending["ended_at"] is None
    worker.tick()
    after = latest(client, project, before)
    assert after["state"] == "running" and after["desired_state"] == "running"
    assert not after["reason"] and after["renewed_at"] >= before["ended_at"]
    for field in ("started_at", "checks", "duration", "token_limit", "used_tokens"):
        assert after[field] == before[field]
    assert action(client, project, after, "renew").status_code == 409
    with worker.sessions.begin() as db:
        assert db.get(RunCommand, key).state == "succeeded"
        assert not db.scalar(select(Attempt.id))
        row = db.get(Run, after["id"])
        assert repairs.run_open(row)
        runs.reconcile(db, worker.settings, now=row.renewed_at + row.duration + 1)
        assert row.state == "stopped" and row.reason == "deadline"


@pytest.mark.parametrize("reason", ["operator", "run_tokens", "gitea", "policy", "early", "blocked"])
def test_no_renewal_of_other_stops_or_stale_policy(client, project, worker, reason):
    run = expired(worker, client, project)
    with worker.sessions.begin() as db:
        row = db.get(Run, run["id"])
        if reason == "gitea":
            row.delivery = "gitea"
        elif reason == "policy":
            db.get(Project, row.project_id).checks = [["false"]]
        elif reason == "early":
            row.started_at = time.time()
        elif reason == "blocked":
            row.state = "blocked"
        else:
            row.reason = reason
    assert action(client, project, run, "renew").status_code == 409
    assert latest(client, project, run)["version"] == run["version"]
