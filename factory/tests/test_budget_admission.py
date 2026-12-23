from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from conftest import dispatch, task
from test_runs import action, create_run, dispatch_run, latest

from agensh_factory.models import Attempt, Run
from agensh_factory.recovery import recover_attempt
from agensh_factory.runner import Runner
from agensh_factory.telemetry import record


def root(project):
    return "/api/projects/" + project["id"]


def set_limit(client, project, **kwargs):
    return client.put(
        root(project) + "/budget",
        json={
            "version": 0,
            "token_limit": 1000,
            "reservation_tokens": 600,
            "max_workers": 2,
            "reason": "integration test",
            "on_exhaustion": "pause",
            **kwargs,
        },
    )


def status(client, project, run=None):
    response = client.get(root(project) + "/budget", params={"run_id": run["id"]} if run else {})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def workers(settings, monkeypatch):
    barrier = Event()
    runners = [Runner(settings) for _ in range(2)]
    for worker in runners:
        # Hold the real leases before the receiver, no provider is contacted.
        monkeypatch.setattr(worker, "execute", lambda _: barrier.wait(timeout=15))
    try:
        yield runners
    finally:
        barrier.set()
        for worker in runners:
            worker.pool.shutdown()
            worker.engine.dispose()


def ready_queue(client, project, **kwargs):
    """Persist the scheduling precondition. These tests end before launch or any model call."""
    run = create_run(client, project, runtime="agensh", workers=2, **kwargs)
    with client.app.state.sessions.begin() as db:
        row = db.get(Run, run["id"])
        row.state = row.desired_state = "running"
        row.preflight = {"transport": "scheduler-test"}
    return run


def test_atomic_reserve_partial_reconcile_restart_and_explicit_release(client, project, workers, settings):
    assert set_limit(client, project).status_code == 200
    assert set_limit(client, project, token_limit=2000).status_code == 409
    run = ready_queue(client, project)
    for _ in range(2):
        assert dispatch_run(client, project, run, task(client, project)).status_code == 202
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda worker: worker.tick(), workers))
    rows = client.get(root(project) + "/attempts").json()
    assert sorted(r["status"] for r in rows) == ["queued", "running"]
    attempt = next(r for r in rows if r["status"] == "running")
    assert attempt["reservation_tokens"] == 600
    summary = status(client, project)
    assert summary["mode"] == "soft" and summary["strict_supported"] is False
    assert summary["project"]["reserved"] == 600 and summary["project"]["available"] == 400
    with workers[0].sessions.begin() as db:
        record(db, project["id"], "abc", {"usage": {"input_tokens": 210, "output_tokens": 45}}, attempt["id"])
        record(db, project["id"], "missing", {"usage": None}, attempt["id"])
        record(
            db,
            project["id"],
            "evaluation",
            {"agent": "final-evaluation", "usage": {"input_tokens": 400, "output_tokens": 900}},
        )
    report = status(client, project)["project"]
    assert (
        report["used"] == 255
        and report["reserved"] == 345
        and report["available"] == 400
        and report["missing"] == 1
    )
    with workers[0].sessions.begin() as db:
        db.get(Attempt, attempt["id"]).lease_until = 0
    workers[1].tick()
    assert status(client, project)["project"]["reserved"] == 345
    workers[0].recover()
    with workers[0].sessions.begin() as db:
        recover_attempt(db, settings, attempt["id"], "confirmed no process", True)
    assert status(client, project)["project"]["reserved"] == 0
    workers[1].tick()
    assert status(client, project)["project"]["reserved"] == 600


def test_strict_unavailable_and_bounds_checked(client, project):
    assert set_limit(client, project, mode="strict").status_code == 409
    assert set_limit(client, project, max_workers=3).status_code == 409
    assert set_limit(client, project, reservation_tokens=1001).status_code == 409
    assert set_limit(client, project, reason=" ").status_code == 422
    assert status(client, project)["policy"]["version"] == 0
    assert (
        client.post(root(project) + "/runs", json={"name": "strict", "budget_mode": "strict"}).status_code
        == 409
    )
    assert (
        client.post(
            root(project) + "/runs", json={"name": "too big", "token_limit": 700, "reservation_tokens": 800}
        ).status_code
        == 409
    )


def test_run_reservation_limited_by_factory_and_released_on_failed_attempt(client, project, workers):
    assert set_limit(client, project, token_limit=2100).status_code == 200
    run = ready_queue(client, project, token_limit=2000, reservation_tokens=800)
    for _ in range(2):
        assert dispatch_run(client, project, run, task(client, project)).status_code == 202
    client.put("/api/system", json={"paused": False, "token_limit": 1400})
    first, second = workers
    first.tick()
    second.tick()
    rows = client.get(root(project) + "/attempts").json()
    assert sorted(r["status"] for r in rows) == ["queued", "running"]
    aid = next(r["id"] for r in rows if r["status"] == "running")
    snapshot = status(client, project, run)
    assert snapshot["run"]["reserved"] == 800 and snapshot["run"]["available"] == 1200
    assert snapshot["factory"]["available"] == 600
    with first.sessions.begin() as db:
        first.finish(db, db.get(Attempt, aid), "failed")
    assert status(client, project, run)["run"]["reserved"] == 0
    second.tick()
    assert status(client, project, run)["run"]["reserved"] == 800


def test_exhausted_budget_refuses_new_work_but_idempotent_replay_succeeds(client, project, workers):
    run = create_run(client, project, token_limit=100)
    item = task(client, project)
    old = dispatch_run(client, project, run, item).json()
    assert action(client, project, run, "start").status_code == 202
    with workers[0].sessions.begin() as db:
        record(db, project["id"], "used", {"usage": {"input_tokens": 100, "output_tokens": 5}}, old["id"])
    assert dispatch_run(client, project, run, item).json()["id"] == old["id"]
    assert dispatch_run(client, project, run, task(client, project)).status_code == 409
    workers[0].tick()
    assert latest(client, project, run)["state"] == "paused"
    assert status(client, project, run)["run"]["warning"] == "exhausted"
    assert set_limit(client, project, token_limit=100, reservation_tokens=50).status_code == 200
    assert dispatch(client, project, task(client, project)).status_code == 409
    assert client.get(root(project) + "/budget?run_id=missing").status_code == 409
