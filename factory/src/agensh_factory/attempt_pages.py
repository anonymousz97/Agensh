"""Scope-bound keyset pagination for attempt history, independent of the legacy list."""

import math
import re

from fastapi import HTTPException
from itsdangerous import BadData, URLSafeSerializer
from sqlalchemy import and_, or_, select

from .domain import get_project
from .models import Attempt, present
from .runs import scoped_run

CURSOR_SALT = "factory-attempt-page-v1"


def attempt_page(db, signing_key, project_id, run_id, limit, cursor):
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

    rows = list(db.scalars(query.order_by(Attempt.created_at.desc(), Attempt.id.desc()).limit(limit + 1)))
    items = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = items[-1]
        next_cursor = signer.dumps(
            {"project_id": project_id, "run_id": run_id, "created_at": last.created_at, "id": last.id}
        )
    return {"items": [present(db, row) for row in items], "next_cursor": next_cursor}
