"""Owner-only task logs. Never parse private transcripts or accept a client filename."""

import json
import os
import re
import stat
import time
from contextlib import ExitStack

from fastapi import APIRouter, HTTPException
from itsdangerous import URLSafeSerializer
from sqlalchemy import and_, or_, select

from .evidence import _sets, _state, excerpt
from .history import Cursor, Limit, _boundary
from .models import Artifact, Attempt, Event, Run, Task

_MAX_CHECK_BYTES = 1024 * 1024
_ID = re.compile("[a-f0-9]{32}")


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
    # Runner and API share the state volume. Pin every path component before the read.
    # Do not follow symlinks, block on pipes, or read other users' or multiply linked files.
    with ExitStack() as stack:
        parent = None
        for segment in (data, "attempts", attempt):
            parent = os.open(segment, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(name, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK, dir_fd=parent)
        stack.callback(os.close, fd)
        meta = os.fstat(fd)
        if (
            not stat.S_ISREG(meta.st_mode)
            or meta.st_nlink != 1
            or meta.st_uid != os.getuid()
            or meta.st_size > _MAX_CHECK_BYTES
            or max(meta.st_mtime, meta.st_ctime) > captured_at
            or meta.st_mode & 0o022
        ):
            return None
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(meta.st_size + 1)
        final = os.fstat(fd)
        if (
            len(raw) != meta.st_size
            or final.st_mtime_ns != meta.st_mtime_ns
            or final.st_nlink != 1
            or final.st_ctime_ns != meta.st_ctime_ns
        ):
            return None
    # Redact the whole bounded file before returning any portion, including multiline keys.
    return excerpt(raw.decode("utf-8", "replace"), limit=_MAX_CHECK_BYTES)


def _extra_text(data, db, row, item):
    # Do not expand a missing, expired, unrecorded or stale excerpt. Only the
    # indexed excerpt is attested. Extra context is a convenience, not evidence.
    if len(item.text) < 4000 or not _ID.fullmatch(row.id):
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
        return text if text and text.endswith(item.text) else None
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

    app.include_router(router)
