"""Read one task per scope. An old run cannot borrow a newer run's approval."""

import json
import time
from typing import Literal

from fastapi import APIRouter, Query
from itsdangerous import URLSafeSerializer
from sqlalchemy import and_, case, func, or_, select

from .attempt_pages import with_sync_run
from .domain import get_project
from .history import Cursor, Limit, _boundary
from .models import Attempt, Delivery, Task, WorkPlan
from .runs import scoped_run

Status = Literal[
    "backlog",
    "ready",
    "assigned",
    "running",
    "staged",
    "review",
    "question",
    "accepting",
    "cancelled",
    "failed",
    "blocked",
    "unknown",
    "unverified",
    "done",
]


def _project_stage():
    return case(
        (and_(Task.status == "done", Task.accepted_attempt_id.is_(None)), "unverified"), else_=Task.status
    )


def _scope(db, project_id, run_id, *, summary=False):
    get_project(db, project_id)
    # A planning conversation is not an implementation deliverable.
    query = (
        select()
        .select_from(Task)
        .where(Task.project_id == project_id, or_(Task.plan_step.is_(None), Task.plan_step > 0))
    )
    state = _project_stage()
    if run_id:
        scoped_run(db, project_id, run_id)
        # A historical run must count the last attempt *within that run* only.
        ranked = (
            select(
                Attempt.id,
                Attempt.task_id,
                Attempt.status,
                func.row_number()
                .over(partition_by=Attempt.task_id, order_by=(Attempt.created_at.desc(), Attempt.id.desc()))
                .label("position"),
            )
            .where(Attempt.project_id == project_id, Attempt.run_id == run_id)
            .subquery()
        )
        planned = select(WorkPlan.id).where(WorkPlan.project_id == project_id, WorkPlan.run_id == run_id)
        query = query.outerjoin(ranked, and_(ranked.c.task_id == Task.id, ranked.c.position == 1)).where(
            or_(ranked.c.id.is_not(None), Task.plan_id.in_(planned))
        )
        latest = ranked.c.id
        state = case(
            (ranked.c.id.is_(None), _project_stage()),
            (
                ranked.c.status == "accepted",
                case(
                    (and_(Task.status == "done", Task.accepted_attempt_id == latest), "done"),
                    else_="unverified",
                ),
            ),
            # A tested author is only the latest attempt if the handoff failed.
            (ranked.c.status.in_(("rejected", "tested")), "failed"),
            (ranked.c.status == "queued", "assigned"),
            else_=ranked.c.status,
        )
    elif not summary:
        latest = (
            select(Attempt.id)
            .where(Attempt.project_id == project_id, Attempt.task_id == Task.id)
            .order_by(Attempt.created_at.desc(), Attempt.id.desc())
            .limit(1)
            .correlate(Task)
            .scalar_subquery()
        )
    if not summary:
        query = query.outerjoin(Attempt, Attempt.id == latest).outerjoin(
            Delivery,
            and_(
                Delivery.attempt_id == Attempt.id,
                Delivery.project_id == project_id,
                Delivery.run_id == Attempt.run_id,
            ),
        )
    return query, state


def totals(db, project_id, run_id):
    now = time.time()
    query, state = _scope(db, project_id, run_id, summary=True)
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
    for task, status, attempt, pull, delivery, external, sync_run_name in rows:
        checks = attempt.checks if attempt else []
        matching = [c for c in checks if attempt.head_sha and c.get("head_sha") == attempt.head_sha]
        yield {
            "id": task.id,
            "title": task.title,
            "sync_run_name": sync_run_name,
            "status": status,
            "attempt_id": attempt.id if attempt else None,
            "attempt_count": counts.get(task.id, 0),
            "repair": attempt.repair if attempt else None,
            "head_sha": attempt.head_sha if attempt else None,
            "delivery": delivery,
            "external": external,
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
                if key not in dependencies
                or not (
                    dependencies[key].status == "done"
                    and dependencies[key].accepted_attempt_id
                    or task.plan_id
                    and task.plan_id == dependencies[key].plan_id
                    and dependencies[key].status == "staged"
                    and dependencies[key].staged_attempt_id
                )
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
        query = with_sync_run(
            query.add_columns(Task, stage, Attempt, Delivery.pull, Delivery.state, Delivery.external)
        )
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
