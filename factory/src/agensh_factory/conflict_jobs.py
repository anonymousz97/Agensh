"""A merge simulation is side-effect free and can be re-claimed after expiry."""

import time

from sqlalchemy import and_, or_, select

from .domain import audit
from .git_read import SHA, branches
from .gitops import GitError, mirror_path
from .merge_check import simulate
from .models import Conflict, Project, identifier

LEASE = 180
RETRIES = 3


def changed(row, refs):
    def sha(key):
        return key if SHA.fullmatch(key) else refs.get(key)

    return sha(row.base_ref) != row.base_sha or sha(row.head_ref) != row.head_sha


def _complete(db, row, result):
    row.lease_id = row.lease_until = None
    row.status = result["status"]
    row.files = result.get("files", [])
    row.path_count = result.get("path_count", len(row.files))
    row.error = result.get("error")
    row.checked_at = time.time()
    row.version += 1
    audit(
        db,
        row.project_id,
        "conflict.checked",
        "runner",
        {
            "id": row.id,
            "status": row.status,
            "base_sha": row.base_sha,
            "head_sha": row.head_sha,
            "version": row.version,
            "tries": row.tries,
        },
    )


def claim(sessions):
    with sessions.begin() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        now = time.time()
        row = db.scalar(
            select(Conflict)
            .where(
                or_(
                    Conflict.status == "queued",
                    and_(Conflict.status == "running", Conflict.lease_until <= now),
                )
            )
            .order_by(Conflict.created_at, Conflict.id)
            .limit(1)
            .with_for_update()
        )
        if not row:
            return None
        if row.tries >= RETRIES:
            _complete(db, row, dict(status="git_error", error="Merge check lease expired repeatedly"))
            return None
        row.status = "running"
        row.tries += 1
        row.version += 1
        row.lease_id = identifier()
        row.lease_until = now + LEASE
        return row


def finish(sessions, job, result):
    with sessions.begin() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        row = db.get(Conflict, job.id, with_for_update=True)
        if (
            not row
            or row.status != "running"
            or job.lease_id != row.lease_id
            or not row.lease_until
            or row.lease_until <= time.time()
            or row.project_id != job.project_id
            or (job.base_sha, job.head_sha) != (row.base_sha, row.head_sha)
        ):
            return False
        _complete(db, row, result)
        return True


def advance(sessions, settings):
    job = claim(sessions)
    if not job:
        return
    with sessions() as db:
        repo = mirror_path(settings, db.get(Project, job.project_id))
    try:
        if changed(job, branches(repo)):
            result = {"status": "stale"}
        else:
            result = simulate(repo, job.base_sha, job.head_sha)
            if changed(job, branches(repo)):
                result = {"status": "stale"}
    except (GitError, OSError):
        result = dict(status="git_error", error="Git mirror is unavailable. Check the runner and retry")
    finish(sessions, job, result)
