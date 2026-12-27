"""Crash only before receipt is safe to replay. A second receiver never inherits a lease."""

import subprocess
import sys
import time

import pytest
from conftest import task
from process_host import Host, kill, until
from sqlalchemy import select
from test_plans import open_run, project_path, request
from test_provider_availability import sample
from test_provider_availability import worker as worker
from test_runs import action, create_run, dispatch_run

from agensh_factory import leases
from agensh_factory.models import Attempt, Event, Run, Task
from agensh_factory.scheduler import Admission


def claim(worker):
    with worker.sessions.begin() as db:
        row = Admission(db, 1, worker.settings).next()
        assert row and row.slot == 1
        return row.id, row.generation


def running(worker, client, project, **extra):
    run = create_run(client, project, **{"auto_recover": True, **extra})
    assert action(client, project, run, "start").is_success
    worker.tick()
    item = task(client, project)
    response = dispatch_run(client, project, run, item)
    assert response.is_success, response.text
    return run, item, response.json()["id"]


def attempts(worker):
    with worker.sessions() as db:
        return db.scalars(select(Attempt).order_by(Attempt.created_at, Attempt.id)).all()


def test_new_command_reuses_only_assignment_and_cannot_replay_delivery(worker, client, project, settings):
    run, item, original = running(worker, client, project)
    key, generation = claim(worker)
    assert original == key
    worker.recover()
    worker.recover()
    before, after = attempts(worker)
    assert before.status == "failed" and not before.slot and before.ended_at
    assert not before.received_at and not (settings.data / "attempts" / original).exists()
    assert after.status == "queued" and after.request_version == before.request_version + 3
    assert after.recovery == {
        "reason": "worker_restart",
        "round": 1,
        "previous_id": original,
        "origin_id": original,
    }
    assert dispatch_run(client, project, run, item).json()["id"] == original
    with worker.sessions.begin() as db, pytest.raises(leases.Fenced):
        leases.renew(db, db.get(Attempt, original), generation)
    worker.tick()
    for future in worker.futures:
        future.result(timeout=20)
    first, latest = attempts(worker)
    assert latest.generation != first.generation
    assert latest.status == "review" and latest.received_at and latest.checks[0]["exit_code"] == 0
    assert dispatch_run(client, project, run, item).json()["id"] == original
    with worker.sessions() as db:
        events = db.scalars(select(Event).where(Event.kind == "attempt.requeued")).all()
        assert len(events) == 1 and events[0].detail["next_id"] == latest.id
        assert db.get(Task, item["id"]).version == latest.request_version + 3


def test_only_two_redeliveries_and_no_spinning(worker, client, project):
    _, _, initial = running(worker, client, project)
    for _ in range(3):
        claim(worker)
        worker.recover()
    first, second, last = attempts(worker)
    assert first.id == initial and first.status == second.status == "failed"
    assert last.status == "unknown" and last.slot == 1
    assert last.recovery["origin_id"] == first.id and last.recovery["round"] == 2
    assert last.recovery["previous_id"] == second.id


@pytest.mark.parametrize(
    "fault",
    [
        "received",
        "receipt",
        "directory",
        "symlink",
        "telemetry",
        "audit",
        "no_begin",
        "changed",
        "actor",
        "generation",
        "cancelled",
        "expired_run",
        "off",
        "missing_generation",
        "disabled",
    ],
)
def test_unconfirmed_or_ineligible_work_remains_fenced(worker, client, project, settings, fault):
    run, item, _ = running(worker, client, project, auto_recover=fault != "off")
    key, _ = claim(worker)
    directory = settings.data / "attempts" / key
    with worker.sessions.begin() as db:
        row = db.get(Attempt, key)
        if fault == "received":
            row.received_at = time.time()
        elif fault in ("directory", "receipt"):
            directory.mkdir(parents=True)
            if fault == "receipt":
                (directory / "execution.receipt").touch()
        elif fault == "symlink":
            directory.parent.mkdir(exist_ok=True)
            directory.symlink_to(directory.parent / "missing")
        elif fault == "telemetry":
            row.telemetry_offset = 1
        elif fault == "audit":
            db.add(
                Event(
                    kind="attempt.received",
                    actor="runner",
                    detail={},
                    project_id=project["id"],
                    attempt_id=key,
                )
            )
        elif fault == "no_begin":
            db.delete(db.scalar(select(Event).where(Event.kind == "session.begin")))
        elif fault == "changed":
            db.get(Task, item["id"]).version += 1
        elif fault == "actor":
            row.requested_by = "former-operator"
        elif fault == "generation":
            row.generation = "unsupported"
        elif fault == "missing_generation":
            row.generation = None
        elif fault == "cancelled":
            row.cancel_requested = True
        elif fault == "expired_run":
            db.get(Run, run["id"]).started_at = time.time() - run["duration"] - 1
        elif fault == "disabled":
            db.get(Run, run["id"]).desired_state = "stopped"
    worker.recover()
    [row] = attempts(worker)
    assert row.status == "unknown" and row.slot == 1


def test_in_process_ambiguous_ack_but_not_a_live_or_expired_receiver(worker, client, project):
    running(worker, client, project)
    key, _ = claim(worker)
    worker.reconcile_ids.add(key)
    worker.tick(controls=False)
    for future in worker.futures:
        future.result(10)
    first, second = attempts(worker)
    assert first.status == "failed" and second.recovery["reason"] == "lost_ack"
    assert second.status == "review"


def test_lease_expiration_alone_never_allows_requeue(worker, client, project):
    running(worker, client, project)
    key, _ = claim(worker)
    with worker.sessions.begin() as db:
        db.get(Attempt, key).lease_until = time.time() - 5
    worker.tick(controls=False)
    [row] = attempts(worker)
    assert row.status == "unknown" and row.slot == 1


def test_restart_preserves_planner_role_model_and_plan(worker, client, project):
    run = open_run(client, project, runtime="auto", workflow="parallel", auto_recover=True, model="account-a")
    proposal = client.post(project_path(project) + "/plans", json=request(run)).raise_for_status().json()
    with worker.sessions.begin() as db:
        sample(db)
    original, _ = claim(worker)
    worker.recover()
    first, second = attempts(worker)
    assert first.id == original and first.status == "failed"
    assert second.status == "queued" and second.agent_role == first.agent_role == "planner"
    assert first.agent_profile == second.agent_profile and second.agent_profile["permissions"] == "read-only"
    assert second.run_id == run["id"] and second.task_id == first.task_id
    with worker.sessions.begin() as db:
        assert db.get(Task, second.task_id).plan_id == proposal["id"]
        assert not Admission(db, 1, worker.settings).next()


def test_restart_cannot_reset_the_single_planner_format_retry(worker, client, project, settings):
    from agensh_factory.assignment import instructions
    from agensh_factory.evidence import index
    from agensh_factory.plans import consume

    run = open_run(client, project, runtime="auto", workflow="parallel", auto_recover=True, model="account-a")
    client.post(project_path(project) + "/plans", json=request(run)).raise_for_status()
    with worker.sessions.begin() as db:
        sample(db)
        row = Admission(db, 1, settings).next()
        row.base_sha = "b" * 40
        index(db, row, agent_text="malformed")
        assert consume(worker, db, row, unchanged=True)
    retry_id, _ = claim(worker)
    worker.recover()
    with worker.sessions.begin() as db:
        sample(db)
        row = Admission(db, 1, settings).next()
        assert row.recovery["previous_id"] == retry_id
        prompt = instructions(settings, row, db.get(Task, row.task_id))
        assert "previous proposal used an invalid format" in prompt
        assert row.base_sha == "b" * 40
        index(db, row, agent_text="still malformed")
        assert consume(worker, db, row, unchanged=True)
    assert [row.status for row in attempts(worker)] == ["failed", "failed", "question"]


@pytest.mark.parametrize("boundary", ["execute", "process"])
def test_sigkill_on_either_side_of_receipt(settings, worker, client, project, boundary):
    """Freeze the actual receiver at an exact boundary, then SIGKILL its entire worker."""
    host = Host(settings)
    host.env.update(FACTORY_CODEX_BINARY="", FACTORY_AGY_BINARY="")
    _, _, original = running(worker, client, project)
    marker = settings.data / "barrier"
    code = """
import sys, threading
from agensh_factory.config import Settings
from agensh_factory.runner import Runner
worker = Runner(Settings.load())
def freeze(*args, **kwargs):
    (worker.settings.data / 'barrier').touch()
    threading.Event().wait(60)
setattr(worker, sys.argv[1], freeze)
worker.run()
"""
    with subprocess.Popen(
        [sys.executable, "-c", code, boundary], env=host.env, start_new_session=True
    ) as child:
        try:
            until(lambda: marker.exists() or child.poll() is not None)
            assert child.poll() is None
        finally:
            if child.poll() is None:
                kill(child)
    receipt = settings.data / "attempts" / original / "execution.receipt"
    assert receipt.exists() is (boundary == "process")
    expected = "unknown" if receipt.exists() else "review"
    with host.worker():
        until(lambda: attempts(worker)[-1].status == expected)
    records = attempts(worker)
    assert len(records) == (1 if receipt.exists() else 2)
    if not receipt.exists():
        assert records[-1].recovery["previous_id"] == original
        assert len(list(receipt.parent.parent.glob("*/execution.receipt"))) == 1
