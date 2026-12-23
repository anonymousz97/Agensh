"""Project history pages ordered by descending creation time and ID."""

import json
import math
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from itsdangerous import BadData, URLSafeSerializer
from sqlalchemy import and_, func, or_, select

from .domain import get_project
from .models import Attempt, Event, Run, Task, Usage, present
from .runs import scoped_run

Limit = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[str | None, Query(min_length=1, max_length=1024)]


def _boundary(signer, cursor):
    try:
        created_at, row_id = signer.loads(cursor)
        if (
            type(created_at) not in (int, float)
            or not math.isfinite(created_at)
            or not isinstance(row_id, str)
            or not 1 <= len(row_id) <= 32
            # Reject alternate encodings of the same signature.
            or signer.dumps([created_at, row_id]) != cursor
        ):
            raise ValueError
    except (BadData, ValueError, TypeError, OverflowError):
        raise HTTPException(422, "Invalid history page cursor") from None
    return created_at, row_id


def _run_totals(db, project_id, items):
    query = (
        select(Usage.run_id, func.sum(Usage.input_tokens + Usage.output_tokens))
        .where(
            Usage.project_id == project_id,
            Usage.run_id.in_([item["id"] for item in items]),
            Usage.final_evaluation.is_(False),
        )
        .group_by(Usage.run_id)
    )
    totals = {run_id: int(total or 0) for run_id, total in db.execute(query)}
    for item in items:
        item["used_tokens"] = totals.get(item["id"], 0)


def register_history_routes(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["history"])

    def page(db, model, project_id, limit, cursor, *, status=None, run_id=None):
        get_project(db, project_id)
        query = select(model).where(model.project_id == project_id)
        if status is not None:
            query = query.where(Task.status == status)
        if run_id is not None:
            scoped_run(db, project_id, run_id)
            attempts = select(Attempt.id).where(Attempt.project_id == project_id, Attempt.run_id == run_id)
            query = query.where(
                or_(Event.detail["run_id"].as_string() == run_id, Event.attempt_id.in_(attempts))
            )

        # Bind the signature to the full scope while allowing a different limit on continuation.
        salt = json.dumps(["factory-history-v1", model.__tablename__, project_id, status, run_id])
        signer = URLSafeSerializer(settings.signing_key, salt=salt)
        if cursor is not None:
            created_at, row_id = _boundary(signer, cursor)
            query = query.where(
                or_(model.created_at < created_at, and_(model.created_at == created_at, model.id < row_id))
            )

        rows = list(db.scalars(query.order_by(model.created_at.desc(), model.id.desc()).limit(limit + 1)))
        next_cursor = None
        if len(rows) > limit:
            rows.pop()
            next_cursor = signer.dumps([rows[-1].created_at, rows[-1].id])
        items = [present(db, row) for row in rows]
        if model is Run and items:
            _run_totals(db, project_id, items)
        return {"items": items, "next_cursor": next_cursor}

    @router.get("/tasks/page")
    def paginated_tasks(
        project_id: str,
        status: str | None = Query(default=None, min_length=1, max_length=20),
        limit: Limit = 50,
        cursor: Cursor = None,
        db=DB,
        user=USER,
    ):
        return page(db, Task, project_id, limit, cursor, status=status)

    @router.get("/runs/page")
    def paginated_runs(project_id: str, limit: Limit = 50, cursor: Cursor = None, db=DB, user=USER):
        return page(db, Run, project_id, limit, cursor)

    @router.get("/events/page")
    def paginated_events(
        project_id: str,
        run_id: str | None = Query(default=None, min_length=1, max_length=32),
        limit: Limit = 50,
        cursor: Cursor = None,
        db=DB,
        user=USER,
    ):
        return page(db, Event, project_id, limit, cursor, run_id=run_id)

    app.include_router(router)
