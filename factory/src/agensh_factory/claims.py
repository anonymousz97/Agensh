"""A collision has a rejected command and a specific existing owner, independent of Git."""

import hashlib
import json

from fastapi.responses import JSONResponse
from itsdangerous import URLSafeSerializer
from sqlalchemy import and_, or_, select

from .domain import get_project
from .history import Cursor, Limit, _boundary
from .models import Attempt, Event, Task

KIND = "assignment.collision"


def reject(db, attempt, payload, actor):
    fingerprint = json.dumps([attempt.task_id, actor, payload.idempotency_key]).encode()
    source = "collision:" + hashlib.sha256(fingerprint).hexdigest()
    if not db.scalar(
        select(Event.id).where(Event.project_id == attempt.project_id, Event.source_key == source)
    ):
        db.add(
            Event(
                project_id=attempt.project_id,
                attempt_id=attempt.id,
                actor=actor,
                kind=KIND,
                source_key=source,
                detail={
                    "task_id": attempt.task_id,
                    "version": payload.version,
                    "owner": attempt.requested_by,
                    "status": attempt.status,
                    "run_id": attempt.run_id,
                    "generation": attempt.generation,
                },
            )
        )
    # Returning a response (instead of raising) commits the audit while retaining HTTP 409.
    return JSONResponse(
        {"detail": "Another command owns this task. See Conflicts for details", "attempt_id": attempt.id},
        status_code=409,
    )


def register_claims(app, DB, USER, settings):
    @app.get("/api/projects/{project_id}/conflicts/claims")
    def claim_collisions(project_id: str, limit: Limit = 25, cursor: Cursor = None, db=DB, user=USER):
        get_project(db, project_id)
        signer = URLSafeSerializer(settings.signing_key, salt=json.dumps(["collisions", project_id]))
        query = (
            select(Event, Attempt.status, Attempt.task_id, Task.title)
            .join(Attempt, and_(Attempt.id == Event.attempt_id, Attempt.project_id == project_id))
            .join(Task, and_(Task.id == Attempt.task_id, Task.project_id == project_id))
            .where(Event.project_id == project_id, Event.kind == KIND)
        )
        if cursor:
            at, key = _boundary(signer, cursor)
            query = query.where(or_(Event.created_at < at, and_(Event.created_at == at, Event.id < key)))
        rows = list(db.execute(query.order_by(Event.created_at.desc(), Event.id.desc()).limit(limit + 1)))
        next_cursor = None
        if len(rows) > limit:
            rows.pop()
            last = rows[-1][0]
            next_cursor = signer.dumps([last.created_at, last.id])
        items = [
            dict(
                id=event.id,
                at=event.created_at,
                actor=event.actor,
                owner=event.detail.get("owner"),
                task_id=task_id,
                title=title,
                attempt_id=event.attempt_id,
                version=event.detail.get("version"),
                when_rejected=event.detail.get("status"),
                status=status,
                active=status in ("queued", "running", "review", "unknown", "accepting"),
            )
            for event, status, task_id, title in rows
        ]
        return {"items": items, "next_cursor": next_cursor}
