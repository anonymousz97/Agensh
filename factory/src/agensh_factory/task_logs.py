"""Owner-only task logs. Never parse private transcripts or accept a client filename."""

import json
import re
import time

from fastapi import APIRouter, HTTPException
from itsdangerous import URLSafeSerializer
from sqlalchemy import and_, or_, select

from .activity import activity
from .activity_changes import changes
from .activity_io import ID, MAX_BYTES, regular
from .evidence import _sets, _state, compact_diagnostics, excerpt
from .history import Cursor, Limit, _boundary
from .models import Artifact, Attempt, Event, Run, Task


def _attempt(db, project_id, task_id, attempt_id):
    row = db.get(Attempt, attempt_id)
    if not row or (row.project_id, row.task_id, row.id) != (project_id, task_id, attempt_id):
        raise HTTPException(404, "Unknown task attempt")
    return row


def _event(row):
    # Commands, raw tool messages and arbitrary detail fields stay private.
    data = row.detail if isinstance(row.detail, dict) else {}
    item = {"id": row.id, "at": row.created_at, "kind": row.kind}
    for name in ("turn", "seq", "slot"):
        value = data.get(name)
        if type(value) is int and 0 <= value < 2**53:
            item[name] = value
    for name in ("status", "stop", "kind"):
        value = data.get(name)
        if (
            isinstance(value, str)
            and re.fullmatch(r"[a-zA-Z][\w.-]{0,47}", value)
            and excerpt(value) == value
        ):
            item["tool" if name == "kind" else name] = value
    if isinstance(data.get("reason"), str) and data["reason"]:
        item["reason"] = excerpt(data["reason"], limit=500)
    return item


def _read_check(data, attempt, name, captured_at):
    raw = regular(data, attempt, name, captured_at=captured_at)
    # Redact the whole bounded file before returning any portion, including multiline keys.
    return excerpt(raw.decode("utf-8", "replace"), limit=MAX_BYTES)


def _extra_text(data, db, row, item):
    # Do not expand a missing, expired, unrecorded or stale excerpt. Only the
    # indexed excerpt is attested. Extra context is a convenience, not evidence.
    if not ID.fullmatch(row.id):
        return None
    for kind, sha, checks in _sets(db, row):
        if kind != item.kind or not (0 <= item.position < len(checks)):
            continue
        check = checks[item.position]
        if not sha or sha != item.head_sha or check.get("head_sha") != sha:
            return None
        name = ("base-" if kind == "base" else "") + f"check-{item.position}.log"
        try:
            text = _read_check(data, row.id, name, item.captured_at)
        except OSError:
            return None
        # Older evidence and short outputs use the usual suffix. New excerpts
        # can sample diagnostics from across the file before including its tail.
        if len(text) > len(item.text) and (
            (len(item.text) == 4000 and text.endswith(item.text))
            or excerpt(compact_diagnostics(text)) == item.text
        ):
            return text
        return None
    return None


def register_task_logs(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}/tasks/{task_id}/logs", tags=["logs"])

    def page(db, query, model, scope, limit, cursor):
        salt = json.dumps(["task-logs-v1", model.__tablename__, *scope])
        signer = URLSafeSerializer(settings.signing_key, salt=salt)
        if cursor:
            at, key = _boundary(signer, cursor)
            query = query.where(or_(model.created_at < at, and_(model.created_at == at, model.id < key)))
        rows = db.execute(query.order_by(model.created_at.desc(), model.id.desc()).limit(limit + 1)).all()
        after = None
        if len(rows) > limit:
            rows.pop()
            after = signer.dumps([rows[-1].created_at, rows[-1].id])
        return rows, after

    # These read routes deliberately retain the default project-owner permission.
    @router.get("")
    def task_log_attempts(
        project_id: str, task_id: str, limit: Limit = 50, cursor: Cursor = None, db=DB, user=USER
    ):
        task = db.get(Task, task_id)
        if not task or task.id != task_id or task.project_id != project_id:
            raise HTTPException(404, "Unknown task")
        q = (
            select(
                Attempt.id,
                Attempt.runtime,
                Attempt.run_id,
                Run.name.label("run_name"),
                Attempt.status,
                Attempt.created_at,
                Attempt.started_at,
                Attempt.ended_at,
            )
            .outerjoin_from(Attempt, Run, (Attempt.project_id == Run.project_id) & (Attempt.run_id == Run.id))
            .where(Attempt.project_id == project_id, Attempt.task_id == task_id)
        )
        rows, after = page(db, q, Attempt, (project_id, task_id), limit, cursor)
        return dict(task_id=task_id, items=[dict(r._mapping) for r in rows], next_cursor=after)

    @router.get("/{attempt_id}")
    def task_log_events(
        project_id: str,
        task_id: str,
        attempt_id: str,
        limit: Limit = 100,
        cursor: Cursor = None,
        db=DB,
        user=USER,
    ):
        a = _attempt(db, project_id, task_id, attempt_id)
        query = select(Event.id, Event.kind, Event.created_at, Event.detail).where(
            Event.project_id == project_id, Event.attempt_id == a.id
        )
        rows, after = page(db, query, Event, (project_id, task_id, a.id), limit, cursor)
        return dict(
            task_id=a.task_id,
            attempt_id=a.id,
            run_id=a.run_id,
            status=a.status,
            runtime=a.runtime,
            observed_at=time.time(),
            items=[_event(r) for r in rows],
            next_cursor=after,
            error=excerpt(a.error) if a.error else None,
            telemetry_error=excerpt(a.telemetry_error) if a.telemetry_error else None,
        )

    @router.get("/{attempt_id}/checks/{artifact_id}")
    def task_check_log(project_id: str, task_id: str, attempt_id: str, artifact_id: str, db=DB, user=USER):
        row = _attempt(db, project_id, task_id, attempt_id)
        item = db.get(Artifact, artifact_id)
        if (
            not item
            or item.id != artifact_id
            or item.attempt_id != row.id
            or item.kind not in ("head", "base")
        ):
            raise HTTPException(404, "Unknown check")
        if _state(item) != "available":
            raise HTTPException(410, "Evidence unavailable")
        full = _extra_text(settings.data, db, row, item)
        return dict(
            task_id=row.task_id,
            attempt_id=row.id,
            artifact_id=item.id,
            scope="filtered" if full is not None else "excerpt",
            text=full if full is not None else item.text,
        )

    @router.get("/{attempt_id}/activity")
    def agent_activity(project_id: str, task_id: str, attempt_id: str, db=DB, user=USER):
        return activity(settings.data, _attempt(db, project_id, task_id, attempt_id))

    @router.get("/{attempt_id}/activity/changes")
    def activity_changes(project_id: str, task_id: str, attempt_id: str, db=DB, user=USER):
        return changes(settings.data, _attempt(db, project_id, task_id, attempt_id))

    @router.get("/{attempt_id}/activity/changes/{file_id}")
    def activity_patch(project_id: str, task_id: str, attempt_id: str, file_id: str, db=DB, user=USER):
        return changes(settings.data, _attempt(db, project_id, task_id, attempt_id), file_id)

    app.include_router(router)
