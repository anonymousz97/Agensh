"""Import a pinned source revision as an ordinary checked, reviewable delivery."""

import time

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .domain import Rejected, audit, enqueue, get_project
from .gitops import GitError, conflict_check, git, mirror_path, resolve
from .models import Attempt, Conflict, Project, Task, present
from .sources import source_git, source_head


class SyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    base_sha: str = Field(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")
    source_sha: str = Field(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")
    idempotency_key: str = Field(min_length=8, max_length=100)


def revisions(settings, project):
    mirror = mirror_path(settings, project)
    base = resolve(mirror, f"refs/heads/{project.base_branch}")
    source = source_head(settings, project)
    try:
        integrated = source == base or git(mirror, "merge-base", base, source) == source
    except GitError:
        # A new source object need not exist in the mirror until the isolated fetch.
        integrated = False
    return {
        "base_sha": base,
        "source_sha": source,
        "integrated": integrated,
        "observed_at": time.time(),
    }


def request_sync(db, settings, project_id, payload, actor):
    project = db.scalar(select(Project).where(Project.id == project_id).with_for_update())
    if project is None:
        raise Rejected("Project not found")
    previous = db.scalar(
        select(Attempt).where(Attempt.project_id == project.id, Attempt.sync_key == payload.idempotency_key)
    )
    if previous:
        if (previous.source_sha, previous.base_sha, previous.run_id) != (
            payload.source_sha,
            payload.base_sha,
            payload.run_id,
        ):
            raise Rejected("Sync key already used with a different revision")
        return previous
    current = revisions(settings, project)
    if current["source_sha"] != payload.source_sha or current["base_sha"] != payload.base_sha:
        raise Rejected("Source or mirror changed. Refresh before requesting a sync")
    if current["integrated"]:
        raise Rejected("Source is already integrated in the mirror")
    if db.scalar(
        select(Attempt.id)
        .where(
            Attempt.project_id == project_id,
            Attempt.runtime == "sync",
            Attempt.status.in_(["queued", "running", "unknown", "review", "accepting"]),
        )
        .limit(1)
    ):
        raise Rejected("Resolve the current sync before starting another")
    task = Task(
        project_id=project_id,
        title=f"Đồng bộ {project.base_branch[:140]} · {payload.source_sha[:10]}",
        description=f"Source {payload.source_sha} → mirror {payload.base_sha}",
        criteria="Chạy đầy đủ acceptance checks và duyệt thay đổi trên revision đã ghim.",
    )
    db.add(task)
    db.flush()
    attempt = enqueue(
        db, project_id, task.id, task.version, "sync", payload.idempotency_key, actor, payload.run_id
    )
    attempt.source_sha, attempt.base_sha, attempt.sync_key = (
        payload.source_sha,
        payload.base_sha,
        payload.idempotency_key,
    )
    audit(db, project_id, "source.sync_requested", actor, {**current, "task_id": task.id}, attempt.id)
    return attempt


def import_source(settings, project, attempt, directory, base):
    if base != attempt.base_sha or source_head(settings, project) != attempt.source_sha:
        raise Rejected("Sync revisions changed while queued. Request a fresh sync")
    ref = f"refs/heads/{project.base_branch}"
    source_git(
        settings,
        project,
        directory,
        "fetch",
        "--no-tags",
        "--no-recurse-submodules",
        "--",
        project.repository,
        ref,
        timeout=120,
    )
    if resolve(directory, "FETCH_HEAD") != attempt.source_sha:
        raise Rejected("Source changed during fetch")
    if git(directory, "merge-base", base, attempt.source_sha) == attempt.source_sha:
        raise Rejected("Source revision is already integrated in this mirror")
    result = conflict_check(directory, base, attempt.source_sha)
    if not result.pop("merge_clean"):
        branch = f"factory-source/{attempt.id}"
        git(
            directory,
            "push",
            str(mirror_path(settings, project)),
            f"{attempt.source_sha}:refs/heads/{branch}",
        )
        return Conflict(
            project_id=project.id,
            base_ref=project.base_branch,
            head_ref=branch,
            owner=attempt.requested_by,
            requested_by=attempt.requested_by,
            **result,
        )
    git(directory, "merge", "--no-edit", "--no-gpg-sign", "--no-verify", attempt.source_sha, timeout=90)
    return None


def register_source_routes(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["source"])

    @router.get("/source")
    def source(project_id: str, db=DB, user=USER):
        project = get_project(db, project_id)
        recent = db.scalar(
            select(Attempt)
            .where(Attempt.project_id == project_id, Attempt.runtime == "sync")
            .order_by(Attempt.created_at.desc())
            .limit(1)
        )
        return {**revisions(settings, project), "latest": present(db, recent) if recent else None}

    @router.post("/sync", status_code=202)
    def sync(project_id: str, payload: SyncRequest, db=DB, user=USER):
        return present(db, request_sync(db, settings, project_id, payload, user))

    app.include_router(router)
