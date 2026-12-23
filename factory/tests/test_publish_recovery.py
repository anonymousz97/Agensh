"""A publish ACK can disappear after Git or the private forge has already changed."""

import os

import pytest
from conftest import dispatch, task
from sqlalchemy import select
from test_delivery import change, service, sync

from agensh_factory import forge_policy, isolated_ci, stack
from agensh_factory.domain import Rejected
from agensh_factory.models import Attempt, Delivery, Event, Run, Task
from agensh_factory.preflight import ci_flags
from agensh_factory.recovery import recover_attempt
from agensh_factory.runner import Cancelled, Runner


def crash(worker, attempt, error=SystemExit):
    worker.tick()
    (future,) = worker.futures
    if error is SystemExit:
        with pytest.raises(SystemExit):
            future.result(timeout=120)
    else:
        future.result(timeout=120)
    worker.tick()
    with worker.sessions() as db:
        row = db.get(Attempt, attempt["id"])
        assert row.status == "unknown" and row.slot == 1
        assert db.get(Task, row.task_id).status == "blocked"
    return row


def test_local_push_preserves_sha_after_lost_ack(client, project, settings, monkeypatch):
    worker = Runner(settings)
    try:
        cmd = dispatch(client, project, task(client, project)).json()

        def interrupted(*args, **kwargs):
            raise SystemExit("Simulated loss after push")

        monkeypatch.setattr(worker, "finish", interrupted)
        row = crash(worker, cmd)
        with worker.sessions.begin() as db:
            recover_attempt(db, settings, row.id, "Verified stopped local worker", True)
        with worker.sessions() as db:
            event = db.scalar(select(Event).where(Event.kind == "attempt.recovered"))
            assert event.detail["mirror_head"] == row.checkout["sha"]
            current = db.get(Attempt, row.id)
            assert current.status == "failed" and current.head_sha == row.checkout["sha"]
            assert not current.checks and not current.review
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()


@pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="uses temporary Docker Gitea and CI")
@pytest.mark.parametrize("error", [SystemExit, Cancelled])
def test_pr_ack_lost_no_duplicate_close_or_release_while_ci_alive(
    client, project, settings, repository, monkeypatch, error
):
    with service(client, project, settings) as (worker, run):
        sha = change(repository, "interrupted publication")
        queued = sync(client, project, run)
        open_pull = forge_policy.open_pull
        created = []

        def interrupted(*args, **kwargs):
            created.append(open_pull(*args, **kwargs))
            raise error("Lost response to POST /pulls")

        monkeypatch.setattr(forge_policy, "open_pull", interrupted)
        row = crash(worker, queued, error)
        assert len(created) == 1 and sha == row.head_sha
        with worker.sessions() as db:
            current = db.get(Run, run["id"])
            assert db.get(Delivery, row.id).pull is None
        labels = [
            "io.agensh.attempt=" + row.id,
            "io.agensh.generation=" + row.generation,
            "io.agensh.project=" + row.project_id,
            "io.agensh.run=" + run["id"],
        ]
        try:
            stack.docker(
                *ci_flags(current),
                "run",
                "--rm",
                "--detach",
                "--network=none",
                *["--label=" + label for label in labels],
                current.preflight["docker"]["ci_image_id"],
                "python3",
                "-c",
                "import time; time.sleep(90)",
            )
            assert isolated_ci.remaining(current, row)
            with pytest.raises(Rejected, match="CI"), worker.sessions.begin() as db:
                recover_attempt(db, settings, row.id, "Check live isolated CI", True)
        finally:
            isolated_ci.remaining(current, row, remove=True)
        with pytest.raises(Rejected, match="open"), worker.sessions.begin() as db:
            recover_attempt(db, settings, row.id, "Inspect unpublished PR", True)
        with stack.connect(settings, current) as repo:
            assert repo.get(f"/pulls/{created[0]}")["state"] == "open"
        with worker.sessions.begin() as db:
            recover_attempt(db, settings, row.id, "Close unpublished PR for retry", True, close_unmerged=True)
        with stack.connect(settings, current) as repo:
            [pr] = repo.get("/pulls", params={"state": "all"})
            assert pr["number"] == created[0] and pr["state"] == "closed" and pr["merged"] is False
            assert repo.head("main") == row.base_sha and repo.head(row.branch) == sha
        with worker.sessions() as db:
            delivery = db.get(Delivery, row.id)
            assert delivery.state == "blocked" and delivery.pull == created[0] and delivery.issue
            assert db.get(Attempt, row.id).status == "failed"
            assert db.get(Task, row.task_id).accepted_attempt_id is None
            assert (
                db.scalar(select(Event).where(Event.kind == "attempt.recovered")).detail["pull"]
                == pr["number"]
            )


def test_uncertain_local_push_error_fences_until_verified(client, project, settings, monkeypatch):
    from agensh_factory import runner
    from agensh_factory.gitops import GitError

    real = runner.git

    def acknowledged_late(path, cmd, *args, **kwargs):
        result = real(path, cmd, *args, **kwargs)
        if cmd == "push":
            raise GitError("Lost Git result")
        return result

    worker = Runner(settings)
    monkeypatch.setattr(runner, "git", acknowledged_late)
    try:
        attempt = dispatch(client, project, task(client, project)).json()
        worker.tick()
        (future,) = worker.futures
        future.result(timeout=10)
        with worker.sessions.begin() as db:
            row = db.get(Attempt, attempt["id"])
            assert row.status == "unknown" and row.head_sha is None and row.slot
            recover_attempt(db, settings, row.id, "Inspect private branch after lost acknowledgement", True)
            assert row.status == "failed" and row.head_sha == row.checkout["sha"]
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()
