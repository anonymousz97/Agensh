"""A concurrent SQLite write must not slip between a lease check and its effect."""

import sqlite3

import pytest
from conftest import dispatch, task

from agensh_factory.runner import Runner


def test_receiver_holds_write_lock_before_validating_lease(settings, client, project, monkeypatch):
    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("MySQL performs row locking with SELECT FOR UPDATE")
    worker = Runner(settings)
    observed = []
    assignment = worker.assignment

    def verify(*args, **kwargs):
        result = assignment(*args, **kwargs)
        competing = sqlite3.connect(worker.engine.url.database, timeout=0)
        try:
            competing.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            assert "locked" in str(error)
            observed.append(True)
        else:
            observed.append(False)
        finally:
            competing.close()
        return result

    monkeypatch.setattr(worker, "assignment", verify)
    try:
        assert dispatch(client, project, task(client, project)).status_code == 202
        worker.tick()
        (future,) = worker.futures
        future.result(10)
        assert len(observed) >= 5 and all(observed)
        assert client.get("/api/projects/" + project["id"] + "/attempts").json()[0]["status"] == "review"
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()


def test_run_completion_locks_parent_before_audit(settings, client, project, monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.exc import OperationalError
    from test_runs import action, create_run, latest

    from agensh_factory import prepare
    from agensh_factory.models import Project

    if not settings.database_url.startswith("mysql"):
        pytest.skip("MySQL row lock order at run completion")
    observed = []
    original = prepare.complete

    def observe(db, row, *args, **kwargs):
        # The supervisor holds Project before locking Run. If it can
        # acquire Project here, inserting the checkpoint can deadlock.
        with client.app.state.sessions.begin() as monitor:
            with pytest.raises(OperationalError) as failure:
                monitor.scalar(
                    select(Project).where(Project.id == row.project_id).with_for_update(nowait=True)
                )
            assert failure.value.orig.args[0] == 3572
        observed.append(row.id)
        return original(db, row, *args, **kwargs)

    monkeypatch.setattr(prepare, "complete", observe)
    run = create_run(client, project)
    assert action(client, project, run, "start").status_code == 202
    prepare.advance(client.app.state.sessions, settings)
    assert observed == [run["id"]]
    assert latest(client, project, run)["state"] == "running"
