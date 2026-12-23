"""A merge simulation is side-effect free and can be re-claimed after expiry."""

import time

from sqlalchemy import and_, or_, select

from .domain import audit
from .git_read import SHA, branches, read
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


def _resolve(db, job):
    if job.status not in ("clean", "overlap"):
        return
    previous = job.recheck_of
    seen = set()
    while previous and previous not in seen:
        seen.add(previous)
        row = db.get(Conflict, previous, with_for_update=True)
        if not row or row.project_id != job.project_id or row.resolution_id:
            break
        if (row.base_sha, row.head_sha) != (job.base_sha, job.head_sha) and (
            row.status in ("confirmed", "stale", "git_error")
            or (row.status == "overlap" and job.status == "clean")
        ):
            row.resolution_id = job.id
            row.version += 1
            audit(
                db,
                job.project_id,
                "conflict.resolved",
                "runner",
                {
                    "id": row.id,
                    "recheck": job.id,
                    "base_sha": job.base_sha,
                    "head_sha": job.head_sha,
                    "requested_by": job.requested_by,
                },
            )
        previous = row.recheck_of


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
        _resolve(db, row)
        return True


def advance(sessions, settings):
    job = claim(sessions)
    if not job:
        return
    with sessions() as db:
        repo = mirror_path(settings, db.get(Project, job.project_id))
        previous = job.recheck_of
        required = set()
        visited = set()
        while previous and previous not in visited:
            visited.add(previous)
            parent = db.get(Conflict, previous)
            if not parent or parent.project_id != job.project_id:
                history_valid = False
                break
            if parent.head_ref != job.head_ref:
                required.add(parent.head_sha)
            previous = parent.recheck_of
        else:
            history_valid = not previous
    try:
        if not history_valid:
            result = {"status": "git_error", "error": "Cannot verify previous conflict evidence"}
        elif changed(job, branches(repo)):
            result = {"status": "stale"}
        else:
            # Check every disputed head, even on retries of failed replacements.
            # A nonempty rev-list means at least one commit is not in the repair.
            if required and read(
                repo,
                "rev-list",
                "--max-count=1",
                "--stdin",
                "--",
                limit=128,
                stdin=("\n".join(sorted(required)) + "\n^" + job.head_sha + "\n").encode(),
            ):
                result = {
                    "status": "git_error",
                    "error": "Replacement branch must descend from the disputed head",
                }
            else:
                result = simulate(repo, job.base_sha, job.head_sha)
            if changed(job, branches(repo)):
                result = {"status": "stale"}
    except (GitError, OSError):
        result = dict(status="git_error", error="Git mirror is unavailable. Check the runner and retry")
    finish(sessions, job, result)
