"""Read one task per scope. An old run cannot borrow a newer run's approval."""

import json
import time
from typing import Literal

from fastapi import APIRouter, Query
from itsdangerous import URLSafeSerializer
from sqlalchemy import and_, case, func, or_, select

from .domain import get_project
from .history import Cursor, Limit, _boundary
from .models import Attempt, Delivery, Run, Task
from .runs import scoped_run

Status = Literal[
    "backlog",
    "ready",
    "assigned",
    "running",
    "review",
    "accepting",
    "cancelled",
    "failed",
    "blocked",
    "unknown",
    "unverified",
    "done",
]


def _scope(db, project_id, run_id):
    project = get_project(db, project_id)
    where = [Attempt.project_id == project_id, Attempt.task_id == Task.id]
    if run_id:
        scoped_run(db, project_id, run_id)
        where.append(Attempt.run_id == run_id)
    latest = (
        select(Attempt.id)
        .where(*where)
        .order_by(Attempt.created_at.desc(), Attempt.id.desc())
        .limit(1)
        .correlate(Task)
        .scalar_subquery()
    )
    query = (
        select()
        .select_from(Task)
        .join(Attempt, Attempt.id == latest, isouter=run_id is None)
        .outerjoin(Delivery, and_(Delivery.attempt_id == Attempt.id, Delivery.project_id == project_id))
        .outerjoin(Run, and_(Run.id == Attempt.run_id, Run.project_id == project_id))
        .where(Task.project_id == project_id)
    )
    state = Task.status
    if run_id:
        state = case(
            {"accepted": "done", "rejected": "failed", "queued": "assigned"},
            value=Attempt.status,
            else_=Attempt.status,
        )
    merged = and_(
        Delivery.state == "merged",
        Delivery.head_sha == Attempt.head_sha,
        Delivery.receipt["merge_sha"].as_string() == Attempt.head_sha,
    )
    verified = and_(
        Task.status == "done",
        Attempt.status == "accepted",
        Attempt.head_sha.is_not(None),
        Attempt.review["head_sha"].as_string() == Attempt.head_sha,
        Attempt.review["actor"].as_string().is_not(None),
        merged
        if project.require_pr
        else or_(
            merged,
            and_(Delivery.attempt_id.is_(None), or_(Attempt.run_id.is_(None), Run.delivery == "local")),
        ),
    )
    # SQL NULL is not evidence. Use a positive test before falling back.
    status = case((verified, "done"), (state == "done", "unverified"), else_=state)
    return query, status


def totals(db, project_id, run_id):
    now = time.time()
    query, state = _scope(db, project_id, run_id)
    query = query.add_columns(
        state.label("stage"),
        func.count(),
        func.sum(case((Task.updated_at.between(now - 86400, now), 1), else_=0)),
        func.avg(case((Task.updated_at >= Task.created_at, Task.updated_at - Task.created_at))),
    ).group_by("stage")
    counts, recent, lead = {}, 0, None
    for status, total, last_day, mean in db.execute(query):
        counts[status] = total
        if status == "done":
            recent, lead = int(last_day), float(mean) if mean is not None else None
    return {
        "counts": counts,
        "total": sum(counts.values()),
        "accepted": counts.get("done", 0),
        "accepted_24h": recent,
        "mean_lead_seconds": lead,
        "observed_at": now,
        "coverage": "partial" if counts.keys() & {"unverified", "unknown", "blocked"} else "recorded",
        "source": "latest-run-attempt-per-task" if run_id else "factory-state",
    }


def _rows(db, project_id, run_id, rows):
    keys = {key for task, *_ in rows for key in task.dependencies}
    dependencies = (
        {t.id: t for t in db.scalars(select(Task).where(Task.project_id == project_id, Task.id.in_(keys)))}
        if keys
        else {}
    )
    attempts = (
        select(Attempt.task_id, func.count())
        .where(Attempt.project_id == project_id, Attempt.task_id.in_([row[0].id for row in rows]))
        .group_by(Attempt.task_id)
    )
    if run_id:
        attempts = attempts.where(Attempt.run_id == run_id)
    counts = dict(db.execute(attempts).all()) if rows else {}
    for task, status, attempt, pull, delivery in rows:
        checks = attempt.checks if attempt else []
        matching = [c for c in checks if attempt.head_sha and c.get("head_sha") == attempt.head_sha]
        yield {
            "id": task.id,
            "title": task.title,
            "status": status,
            "attempt_id": attempt.id if attempt else None,
            "attempt_count": counts.get(task.id, 0),
            "head_sha": attempt.head_sha if attempt else None,
            "delivery": delivery,
            "pull": pull,
            "reviewer": (attempt.review or {}).get("actor") if attempt and status == "done" else None,
            "checks": {
                "passed": sum(type(c.get("exit_code")) is int and c["exit_code"] == 0 for c in matching),
                "total": len(checks),
                "stale": len(checks) - len(matching),
            },
            "blocked_by": [
                {"id": key, "title": dependencies[key].title if key in dependencies else None}
                for key in task.dependencies
                if key not in dependencies or dependencies[key].status != "done"
            ],
        }


def register_progress(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["progress"])

    @router.get("/progress")
    def progress(
        project_id: str, run_id: str | None = Query(None, min_length=1, max_length=32), db=DB, user=USER
    ):
        return totals(db, project_id, run_id)

    @router.get("/progress/page")
    def pipeline(
        project_id: str,
        run_id: str | None = Query(None, min_length=1, max_length=32),
        status: Status | None = None,
        limit: Limit = 25,
        cursor: Cursor = None,
        db=DB,
        user=USER,
    ):
        query, stage = _scope(db, project_id, run_id)
        query = query.add_columns(Task, stage, Attempt, Delivery.pull, Delivery.state)
        if status:
            query = query.where(stage == status)
        signer = URLSafeSerializer(
            settings.signing_key, salt=json.dumps(["pipeline", project_id, run_id, status])
        )
        if cursor:
            at, key = _boundary(signer, cursor)
            query = query.where(or_(Task.created_at < at, and_(Task.created_at == at, Task.id < key)))
        rows = list(db.execute(query.order_by(Task.created_at.desc(), Task.id.desc()).limit(limit + 1)))
        following = None
        if len(rows) > limit:
            rows.pop()
            task = rows[-1][0]
            following = signer.dumps([task.created_at, task.id])
        return {"items": list(_rows(db, project_id, run_id, rows)), "next_cursor": following}

    app.include_router(router)
