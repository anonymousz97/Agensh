"""Historical work must not be re-enqueued when the destination becomes writable."""

import pytest
from conftest import task
from sqlalchemy import select
from test_runs import action, create_run, dispatch_run

from agensh_factory.domain import Rejected
from agensh_factory.gitops import resolve
from agensh_factory.models import Attempt, Conflict, Control, Delivery, Event, Run, RunCommand, Task
from agensh_factory.runner import Runner


def test_pending_command_and_merge_intent_frozen_until_operator_reconciles(
    client, project, repository, settings
):
    from agensh_factory.restore_state import hold, release

    run = create_run(client, project)
    queued = dispatch_run(client, project, run, task(client, project)).json()
    assert action(client, project, run, "start").status_code == 202
    sessions = client.app.state.sessions
    pid = project["id"]
    src = resolve(repository, "HEAD")
    identifier = "5" * 32
    summary = {"id": identifier, "projects": {pid: {"base": "main", "head": src}}}
    with sessions.begin() as db:
        other = Task(project_id=pid, title="Submitted change", criteria="Peer review", status="review")
        db.add(other)
        db.flush()
        active = Attempt(
            project_id=pid,
            task_id=other.id,
            run_id=run["id"],
            generation="6" * 32,
            runtime="agensh",
            idempotency_key="pending-merge",
            status="accepting",
            head_sha="e" * 40,
        )
        db.add(active)
        db.flush()
        db.add(
            Delivery(
                project_id=pid,
                attempt_id=active.id,
                run_id=run["id"],
                generation=active.generation,
                state="integrating",
                pull=3,
                head_sha=active.head_sha,
                base_sha=src,
                locked_project=pid,
                receipt={"phase": "submitted", "head_sha": active.head_sha},
            )
        )
        db.add(
            Conflict(
                project_id=pid, base_ref="main", head_ref="main", base_sha=src, head_sha=src, status="queued"
            )
        )
        db.flush()
        assert hold(db, settings, summary) == 2
    with sessions() as db:
        assert db.get(Control, 1).restore_id == identifier
        assert db.get(Run, run["id"]).state == "stopped"
        assert db.scalar(select(RunCommand)).state == "failed"
        assert db.scalar(select(Conflict)).status == "stale"
        assert db.get(Attempt, queued["id"]).status == "unknown"
        previous = db.get(Delivery, active.id)
        assert previous.locked_project is None and previous.state == "blocked"
        assert previous.receipt["phase"] == "submitted"
        assert db.get(Task, other.id).status == "blocked"
    for key, checks in [(identifier, (False, True)), (identifier, (True, False)), ("0" * 32, (True, True))]:
        with pytest.raises(Rejected), sessions.begin() as db:
            release(db, settings, key, "Inspected original host", *checks)
    with sessions.begin() as db:
        assert (
            release(db, settings, identifier, "Verified old host and publication receipts", True, True) == 2
        )
    with pytest.raises(Rejected), sessions.begin() as db:
        release(db, settings, identifier, "Rejected repeated release", True, True)
    assert client.get("/api/system").json()["paused"]
    client.put("/api/system", json={"paused": False, "token_limit": 0}).raise_for_status()
    worker = Runner(settings)
    try:
        worker.recover()
        worker.tick()
        assert not worker.futures
        with sessions() as db:
            assert db.get(Attempt, queued["id"]).status == "cancelled"
            assert db.get(Attempt, active.id).status == "failed"
            assert db.get(Task, other.id).accepted_attempt_id is None
            assert db.get(Task, other.id).status == "failed"
            assert db.get(Delivery, active.id).state == "blocked"
            assert db.get(Run, run["id"]).state == "stopped"
            assert len(list(db.scalars(select(Event).where(Event.kind == "restore.held")))) == 2
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()
