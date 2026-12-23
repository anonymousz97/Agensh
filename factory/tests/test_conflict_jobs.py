import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import select

from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Conflict, Event, Project


def queued(client, project, settings):
    with client.app.state.sessions.begin() as db:
        p = db.get(Project, project["id"])
        repo = mirror_path(settings, p)
        sha = resolve(repo, "main")
        git(repo, "branch", "new", sha)
        job = Conflict(
            project_id=p.id,
            base_ref="main",
            head_ref="new",
            base_sha=sha,
            head_sha=sha,
            status="queued",
            owner="operator",
        )
        db.add(job)
        db.flush()
        return job.id, repo


def test_only_one_claim_and_expired_worker_cannot_overwrite_new_result(client, project, settings):
    from agensh_factory import conflict_jobs

    key, repo = queued(client, project, settings)
    sessions = client.app.state.sessions
    barrier = Barrier(2)

    def claim(_):
        barrier.wait(5)
        return conflict_jobs.claim(sessions)

    with ThreadPoolExecutor(2) as pool:
        [previous] = [job for job in pool.map(claim, [1, 2]) if job]
    with sessions.begin() as db:
        row = db.get(Conflict, key)
        assert row.status == "running" and row.lease_until > time.time() and row.tries == 1
        row.lease_until = time.time() - 1
    conflict_jobs.advance(sessions, settings)
    assert not conflict_jobs.finish(sessions, previous, {"status": "confirmed", "files": ["fake"]})
    with sessions() as db:
        row = db.get(Conflict, key)
        assert row.status == "clean" and row.tries == 2 and row.lease_id is None
        assert len(list(db.scalars(select(Event).where(Event.kind == "conflict.checked")))) == 1


def test_moved_head_is_stale_before_or_after_git_work(client, project, settings, monkeypatch):
    from agensh_factory import conflict_jobs

    key, repo = queued(client, project, settings)
    sessions = client.app.state.sessions
    original = conflict_jobs.simulate

    def move(*args):
        result = original(*args)
        git(repo, "branch", "-D", "new")
        return result

    monkeypatch.setattr(conflict_jobs, "simulate", move)
    conflict_jobs.advance(sessions, settings)
    with sessions() as db:
        row = db.get(Conflict, key)
        assert row.status == "stale" and not row.files
    with sessions.begin() as db:
        db.get(Conflict, key).status = "queued"
    monkeypatch.setattr(conflict_jobs, "simulate", lambda *_: (_ for _ in ()).throw(AssertionError()))
    conflict_jobs.advance(sessions, settings)
    with sessions() as db:
        assert db.get(Conflict, key).status == "stale"


def test_expiry_retries_are_bounded(client, project, settings):
    from agensh_factory import conflict_jobs

    key, _ = queued(client, project, settings)
    sessions = client.app.state.sessions
    for _ in range(3):
        assert conflict_jobs.claim(sessions)
        with sessions.begin() as db:
            db.get(Conflict, key).lease_until = 0
    assert conflict_jobs.claim(sessions) is None
    with sessions() as db:
        assert db.get(Conflict, key).status == "git_error"
