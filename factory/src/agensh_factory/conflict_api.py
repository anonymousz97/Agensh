"""Conflict commands are durable requests, not HTTP-bound Git merges."""

from fastapi import APIRouter
from sqlalchemy import select

from .conflict_jobs import changed
from .domain import Rejected, audit, get_project
from .git_read import branches, pin
from .gitops import GitError, mirror_path
from .models import Conflict, Project, present
from .schemas import ConflictInput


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


def enqueue(db, settings, project_id, payload, user, *, recheck_of=None):
    project = db.get(Project, project_id, with_for_update=True)
    if not project or project.id != project_id:
        raise Rejected("Project not found")
    repo = mirror_path(settings, project)
    if payload.idempotency_key:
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
        owner=user,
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
        refs = _refs(repo) if rows else {}
        return [view(db, row, refs) for row in rows]

    @router.post("/conflicts", status_code=202)
    def check_conflict(project_id: str, payload: ConflictInput, db=DB, user=USER):
        return enqueue(db, settings, project_id, payload, user)

    app.include_router(router)
