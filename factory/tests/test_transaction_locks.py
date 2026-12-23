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
