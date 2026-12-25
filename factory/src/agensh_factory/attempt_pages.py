"""Scope-bound keyset pagination for attempt history, independent of the legacy list."""

import math
import re

from fastapi import HTTPException
from itsdangerous import BadData, URLSafeSerializer
from sqlalchemy import and_, or_, select

from .domain import get_project
from .models import Attempt, Run, Task, present
from .runs import scoped_run

CURSOR_SALT = "factory-attempt-page-v1"


def with_sync_run(query):
    """Name imports from their own run, even when it is outside the loaded run page."""
    return query.add_columns(Run.name).outerjoin_from(
        Attempt,
        Run,
        and_(Attempt.runtime == "sync", Run.id == Attempt.run_id, Run.project_id == Attempt.project_id),
    )


def attempt_summary(db, row, sync_run_name):
    item = present(db, row)
    if sync_run_name:
        item["sync_run_name"] = sync_run_name
    return item


def history_items(db, query, *, with_task_title):
    if not with_task_title:
        return [present(db, row) for row in db.scalars(query)]
    # Fetch only a title, without dropping historical rows missing a matching task.
    joined = query.add_columns(Task.title).outerjoin(
        Task, and_(Task.id == Attempt.task_id, Task.project_id == Attempt.project_id)
    )
    return [
        {**attempt_summary(db, row, name), "task_title": title}
        for row, title, name in db.execute(with_sync_run(joined))
    ]


def attempt_page(db, signing_key, project_id, run_id, limit, cursor, *, with_task_title=False):
    get_project(db, project_id)
    if run_id is not None:
        scoped_run(db, project_id, run_id)

    signer = URLSafeSerializer(signing_key, salt=CURSOR_SALT)
    query = select(Attempt).where(Attempt.project_id == project_id)
    if run_id is not None:
        query = query.where(Attempt.run_id == run_id)
    if cursor is not None:
        try:
            boundary = signer.loads(cursor)
            if (
                not isinstance(boundary, dict)
                or set(boundary) != {"project_id", "run_id", "created_at", "id"}
                or boundary["project_id"] != project_id
                or boundary["run_id"] != run_id
                or type(boundary["created_at"]) not in (int, float)
                or not math.isfinite(boundary["created_at"])
                or not isinstance(boundary["id"], str)
                or not re.fullmatch(r"[0-9a-f]{32}", boundary["id"])
            ):
                raise ValueError("Invalid cursor payload or scope")
        except (BadData, ValueError, TypeError, OverflowError):
            raise HTTPException(422, "Invalid attempt page cursor") from None
        query = query.where(
            or_(
                Attempt.created_at < boundary["created_at"],
                and_(Attempt.created_at == boundary["created_at"], Attempt.id < boundary["id"]),
            )
        )

    query = query.order_by(Attempt.created_at.desc(), Attempt.id.desc()).limit(limit + 1)
    rows = history_items(db, query, with_task_title=with_task_title)
    items = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = items[-1]
        next_cursor = signer.dumps(
            {"project_id": project_id, "run_id": run_id, "created_at": last["created_at"], "id": last["id"]}
        )
    return {"items": items, "next_cursor": next_cursor}
