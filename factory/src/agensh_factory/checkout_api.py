"""Join runner observations and delivery metadata without opening worker directories."""

import json
import re

from fastapi import Query
from itsdangerous import URLSafeSerializer
from sqlalchemy import and_, or_, select

from .attempt_pages import with_sync_run
from .domain import get_project
from .history import Cursor, Limit, _boundary
from .models import Attempt, Delivery, Task
from .runs import scoped_run


def _query(project_id):
    return with_sync_run(
        select(Attempt, Task.title, Delivery)
        .join(Task, and_(Task.id == Attempt.task_id, Task.project_id == project_id))
        .outerjoin(
            Delivery,
            and_(
                Delivery.attempt_id == Attempt.id,
                Delivery.project_id == project_id,
                Delivery.run_id == Attempt.run_id,
            ),
        )
        .where(Attempt.project_id == project_id)
    )


def _summary(row, title, delivery, sync_run_name, branch_sha=None):
    sha = branch_sha or row.head_sha
    stale = bool(branch_sha and row.head_sha != branch_sha) or bool(delivery and delivery.head_sha != sha)
    passed = sum(
        bool(sha) and c.get("head_sha") == sha and type(c.get("exit_code")) is int and c["exit_code"] == 0
        for c in row.checks
    )
    return {
        "id": row.id,
        "task_id": row.task_id,
        "title": title,
        "sync_run_name": sync_run_name,
        "status": row.status,
        "run_id": row.run_id,
        "branch": row.branch,
        "base_sha": row.base_sha,
        "head_sha": row.head_sha,
        "passed": passed,
        "total": len(row.checks),
        "stale": stale,
        "pull": delivery.pull if delivery else None,
        "delivery": delivery.state if delivery else None,
        "external": delivery.external if delivery else None,
        "observation": row.checkout or {"state": "unavailable", "seen_at": None},
    }


def attach_attempts(db, project_id, branches):
    # Several check-only attempts can have the same head. A SHA alone isn't ownership.
    refs = {b["name"]: b for b in branches}
    ids = [name.split("/")[1] for name in refs if re.fullmatch("factory/[a-f0-9]{32}", name)]
    if ids:
        for row, title, delivery, name in db.execute(_query(project_id).where(Attempt.id.in_(ids))):
            branch = refs.get("factory/" + row.id)
            if branch and row.branch == branch["name"]:
                branch["attempt"] = _summary(row, title, delivery, name, branch["sha"])


def register_checkouts(router, DB, USER, settings):
    @router.get("/git/worktrees")
    def worker_checkouts(
        project_id: str,
        run_id: str | None = Query(None, min_length=1, max_length=32),
        limit: Limit = 25,
        cursor: Cursor = None,
        db=DB,
        user=USER,
    ):
        get_project(db, project_id)
        query = _query(project_id).where(Attempt.workspace.is_not(None))
        if run_id:
            scoped_run(db, project_id, run_id)
            query = query.where(Attempt.run_id == run_id)
        signer = URLSafeSerializer(
            settings.signing_key, salt=json.dumps(["worker-clones", project_id, run_id])
        )
        if cursor:
            at, key = _boundary(signer, cursor)
            query = query.where(
                or_(Attempt.created_at < at, and_(Attempt.created_at == at, Attempt.id < key))
            )
        rows = list(db.execute(query.order_by(Attempt.created_at.desc(), Attempt.id.desc()).limit(limit + 1)))
        following = None
        if len(rows) > limit:
            rows.pop()
            last = rows[-1][0]
            following = signer.dumps([last.created_at, last.id])
        return {"items": [_summary(*row) for row in rows], "next_cursor": following}
