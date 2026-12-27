"""Conflict commands are durable requests, not HTTP-bound Git merges."""

import json
import time
from typing import Literal

from fastapi import APIRouter, Query
from itsdangerous import URLSafeSerializer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select

from .conflict_jobs import changed
from .domain import Rejected, audit, get_project
from .git_read import branches, pin
from .gitops import GitError, mirror_path
from .history import Cursor, Limit, _boundary
from .models import Attempt, Conflict, Event, Membership, Project, Task, WorkPlan, present
from .schemas import ConflictInput


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=120)
    version: int = Field(ge=1)


class Recheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    expected_base: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")
    expected_head: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")
    replacement_head: str | None = Field(default=None, min_length=1, max_length=200)
    idempotency_key: str = Field(min_length=8, max_length=100)


def _refs(repo):
    try:
        return branches(repo)
    except (GitError, OSError):
        return None


def view(db, row, refs):
    result = present(db, row)
    result["stale"] = row.status == "stale" or (changed(row, refs) if refs is not None else None)
    if row.status in ("queued", "running"):
        result["checked_at"] = None
    result["merge_clean"] = {"clean": True, "overlap": True, "confirmed": False}.get(row.status)
    result["path_count"] = row.path_count if row.path_count is not None else len(row.files)
    if row.error and db.info["role"] != "owner":
        result["error"] = "Git check failed. Contact the project owner"
    return result


def _views(db, repo, rows):
    refs = _refs(repo) if rows else {}
    keys = [row.resolution_id for row in rows if row.resolution_id]
    resolutions = (
        {
            r.id: r
            for r in db.scalars(
                select(Conflict).where(Conflict.id.in_(keys), Conflict.project_id == rows[0].project_id)
            )
        }
        if keys
        else {}
    )
    result = []
    for row in rows:
        entry = view(db, row, refs)
        child = resolutions.get(row.resolution_id)
        if child:
            entry["resolution"] = {
                "head_sha": child.head_sha,
                "base_sha": child.base_sha,
                "checked_at": child.checked_at,
                "stale": changed(child, refs) if refs is not None else None,
            }
        result.append(entry)
    return result


def _locked(db, project_id, conflict_id):
    db.get(Project, project_id, with_for_update=True)
    row = db.get(Conflict, conflict_id, with_for_update=True)
    if not row or row.project_id != project_id or row.id != conflict_id:
        raise Rejected("Conflict not found in this project")
    return row


def enqueue(db, settings, project_id, payload, user, *, parent=None, version=None):
    recheck_of = parent.id if parent else None
    project = db.get(Project, project_id, with_for_update=True)
    if not project or project.id != project_id:
        raise Rejected("Project not found")
    repo = mirror_path(settings, project)
    if payload.idempotency_key:
        if payload.idempotency_key.casefold().startswith("parallel:"):
            raise Rejected("Reserved conflict key. Choose another idempotency key")
        old = db.scalar(
            select(Conflict).where(
                Conflict.project_id == project_id, Conflict.request_key == payload.idempotency_key
            )
        )
        if old:
            if (
                old.requested_by != user
                or old.request_key != payload.idempotency_key
                or old.recheck_of != recheck_of
                or (old.base_ref, old.head_ref) != (payload.base, payload.head)
                or payload.expected_base not in (None, old.base_sha)
                or payload.expected_head not in (None, old.head_sha)
            ):
                raise Rejected("Conflict command key already used by a different request")
            return view(db, old, _refs(repo))

    if parent:
        if (
            parent.resolution_id
            or parent.status in ("running", "queued")
            or parent.version != version
            or db.scalar(
                select(Conflict.id)
                .where(Conflict.recheck_of == parent.id, Conflict.status.in_(("queued", "running")))
                .limit(1)
            )
        ):
            raise Rejected("Already resolved, checking, or changed. Refresh before retrying")
        parent.version += 1
    refs = branches(repo)
    left = pin(repo, refs, payload.base, payload.expected_base)
    right = pin(repo, refs, payload.head, payload.expected_head)
    if not payload.idempotency_key:
        old = db.scalar(
            select(Conflict).where(
                Conflict.project_id == project_id,
                Conflict.base_ref == payload.base,
                Conflict.head_ref == payload.head,
                Conflict.base_sha == left,
                Conflict.head_sha == right,
                Conflict.requested_by == user,
                Conflict.status.in_(("queued", "running")),
                Conflict.recheck_of == recheck_of,
            )
        )
        if old:
            return view(db, old, refs)
    row = Conflict(
        project_id=project_id,
        base_ref=payload.base,
        head_ref=payload.head,
        base_sha=left,
        head_sha=right,
        status="queued",
        owner=parent.owner if parent else user,
        requested_by=user,
        request_key=payload.idempotency_key,
        recheck_of=recheck_of,
    )
    db.add(row)
    db.flush()
    audit(
        db,
        project_id,
        "conflict.queued",
        user,
        {"id": row.id, "base_sha": left, "head_sha": right, "recheck_of": recheck_of},
    )
    return view(db, row, refs)


def multi_input_merges(project_id):
    """History of actual multi-input conflicts, separate from pairwise merge jobs."""
    return (
        select(Event, Task.id, Task.title, Task.status)
        .join(Attempt, and_(Attempt.id == Event.attempt_id, Attempt.project_id == project_id))
        .join(Task, and_(Task.id == Attempt.task_id, Task.project_id == project_id))
        .join(
            WorkPlan,
            and_(
                WorkPlan.id == Task.plan_id,
                WorkPlan.project_id == project_id,
                WorkPlan.run_id == Attempt.run_id,
                WorkPlan.approved_by.is_not(None),
            ),
        )
        .where(
            Event.project_id == project_id,
            Event.kind == "plan.conflict",
            Event.actor == "runner",
            Event.detail["inputs"][2].as_string().is_not(None),
        )
    )


def register_conflicts(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["conflicts"])

    @router.get("/conflicts")
    def conflicts(project_id: str, db=DB, user=USER):
        repo = mirror_path(settings, get_project(db, project_id))
        rows = list(
            db.scalars(
                select(Conflict)
                .where(Conflict.project_id == project_id)
                .order_by(Conflict.created_at.desc(), Conflict.id.desc())
                .limit(100)
            )
        )
        return _views(db, repo, rows)

    @router.post("/conflicts", status_code=202)
    def check_conflict(project_id: str, payload: ConflictInput, db=DB, user=USER):
        return enqueue(db, settings, project_id, payload, user)

    @router.get("/conflicts/summary")
    def conflict_summary(
        project_id: str, search: str | None = Query(None, min_length=1, max_length=200), db=DB, user=USER
    ):
        from .claims import KIND

        project = get_project(db, project_id)
        totals = {}
        resolved = unresolved = 0
        closed = Conflict.resolution_id.is_not(None).label("closed")
        for state, fixed, count in db.execute(
            select(Conflict.status, closed, func.count())
            .where(Conflict.project_id == project_id)
            .group_by(Conflict.status, closed)
        ):
            totals[state] = totals.get(state, 0) + count
            if fixed:
                resolved += count
            elif state in ("confirmed", "overlap", "stale", "git_error"):
                unresolved += count
        claims = db.scalar(
            select(func.count()).select_from(Event).where(Event.project_id == project_id, Event.kind == KIND)
        )
        refs = _refs(mirror_path(settings, project))
        matches = [
            (name, sha)
            for name, sha in (refs or {}).items()
            if not search or search.casefold() in name.casefold()
        ]
        return {
            "counts": totals,
            "open": unresolved,
            "resolved": resolved,
            "claims": claims,
            "merge_attempts": db.scalar(multi_input_merges(project_id).with_only_columns(func.count())),
            "refs": dict(matches[:60]) if refs is not None else None,
            "matching": len(matches),
            "base_sha": (refs or {}).get(project.base_branch),
            "observed_at": time.time(),
            "owners": conflict_owners(project_id, db, user) if db.info["role"] == "owner" else [],
        }

    @router.get("/conflicts/merges")
    def merge_page(project_id: str, cursor: Cursor = None, limit: Limit = 25, db=DB, user=USER):
        get_project(db, project_id)
        signer = URLSafeSerializer(settings.signing_key, salt=json.dumps(["plan-merges", project_id]))
        query = multi_input_merges(project_id)
        if cursor:
            at, key = _boundary(signer, cursor)
            query = query.where(or_(Event.created_at < at, and_(Event.created_at == at, Event.id < key)))
        rows = db.execute(query.order_by(Event.created_at.desc(), Event.id.desc()).limit(limit + 1)).all()
        following = None
        if len(rows) > limit:
            rows.pop()
            last = rows[-1][0]
            following = signer.dumps([last.created_at, last.id])
        items = [
            dict(
                id=event.id,
                attempt_id=event.attempt_id,
                task_id=task_id,
                title=title,
                step_status=status,
                at=event.created_at,
                inputs=event.detail["inputs"],
                files=event.detail.get("files", []),
                path_count=event.detail["count"],
            )
            for event, task_id, title, status in rows
        ]
        return {"items": items, "next_cursor": following}

    @router.get("/conflicts/page")
    def conflict_page(
        project_id: str,
        status: Literal[
            "open", "resolved", "confirmed", "clean", "overlap", "queued", "running", "stale", "git_error"
        ]
        | None = None,
        owner: str | None = Query(None, min_length=1, max_length=120),
        cursor: Cursor = None,
        limit: Limit = 25,
        db=DB,
        user=USER,
    ):
        repo = mirror_path(settings, get_project(db, project_id))
        query = select(Conflict).where(Conflict.project_id == project_id)
        if status == "open":
            query = query.where(
                Conflict.resolution_id.is_(None),
                Conflict.status.in_(("confirmed", "overlap", "stale", "git_error")),
            )
        elif status == "resolved":
            query = query.where(Conflict.resolution_id.is_not(None))
        elif status:
            query = query.where(Conflict.status == status)
        if owner:
            query = query.where(Conflict.owner == owner)
        signer = URLSafeSerializer(
            settings.signing_key, salt=json.dumps(["conflicts", project_id, status, owner])
        )
        if cursor:
            at, key = _boundary(signer, cursor)
            query = query.where(
                or_(Conflict.created_at < at, and_(Conflict.created_at == at, Conflict.id < key))
            )
        rows = list(
            db.scalars(query.order_by(Conflict.created_at.desc(), Conflict.id.desc()).limit(limit + 1))
        )
        following = None
        if len(rows) > limit:
            rows.pop()
            following = signer.dumps([rows[-1].created_at, rows[-1].id])
        return {"items": _views(db, repo, rows), "next_cursor": following}

    @router.get("/conflicts/owners")
    def conflict_owners(project_id: str, db=DB, user=USER):
        get_project(db, project_id)
        return [
            settings.username,
            *db.scalars(
                select(Membership.username)
                .where(Membership.project_id == project_id, Membership.role.in_(("operator", "owner")))
                .order_by(Membership.username)
            ),
        ]

    @router.put("/conflicts/{conflict_id}/owner")
    def assign_conflict(project_id: str, conflict_id: str, payload: Assignment, db=DB, user=USER):
        row = _locked(db, project_id, conflict_id)
        if row.version != payload.version or row.resolution_id:
            raise Rejected("Conflict changed. Refresh before assigning")
        if payload.username != settings.username:
            grant = db.get(Membership, (project_id, payload.username), with_for_update=True)
            if not grant or grant.username != payload.username or grant.role not in ("operator", "owner"):
                raise Rejected("Select an owner or operator of this project")
        if row.owner != payload.username:
            previous = row.owner
            row.owner = payload.username
            row.version += 1
            audit(
                db,
                project_id,
                "conflict.assigned",
                user,
                {"id": row.id, "previous": previous, "owner": row.owner, "version": row.version},
            )
        return view(db, row, _refs(mirror_path(settings, get_project(db, project_id))))

    @router.post("/conflicts/{conflict_id}/recheck", status_code=202)
    def recheck_conflict(project_id: str, conflict_id: str, payload: Recheck, db=DB, user=USER):
        row = _locked(db, project_id, conflict_id)
        request = ConflictInput(
            base=row.base_ref,
            head=payload.replacement_head or row.head_ref,
            expected_base=payload.expected_base,
            expected_head=payload.expected_head,
            idempotency_key=payload.idempotency_key,
        )
        return enqueue(db, settings, project_id, request, user, parent=row, version=payload.version)

    app.include_router(router)
