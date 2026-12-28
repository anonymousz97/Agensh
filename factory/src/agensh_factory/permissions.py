"""Authority belongs to an authenticated account, never to a request header or prompt."""

import hashlib
import json
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from .domain import Rejected, audit, get_project
from .models import Account, Membership, Project, serialize

# Routes are named by FastAPI, not selected from user-provided strings.
# All new routes require ownership until explicitly classified.
GLOBAL_READ = {"me", "system", "projects", "pending_plan_questions"}
PROJECT_READ = {
    "list_plans",
    "plan_detail",
    "project_detail",
    "workspace_advice",
    "project_readiness",
    "project_agents",
    "project_routing",
    "preview_route",
    "preview_agent",
    "tasks",
    "attempts",
    "attempt_detail",
    "paginated_attempts",
    "paginated_tasks",
    "paginated_runs",
    "paginated_events",
    "live_attempts",
    "selected_run",
    "task_detail",
    "events",
    "progress",
    "pipeline",
    "evidence_manifest",
    "list_runs",
    "commands",
    "source",
    "git_inventory",
    "worker_checkouts",
    "git_diff",
    "conflicts",
    "conflict_page",
    "conflict_summary",
    "claim_collisions",
    "usage",
    "project_budget",
    "capacity_report",
    "session_detail",
}
PROJECT_OPERATE = {
    "create_plan",
    "preview_readiness",
    "answer_question",
    "answer_repair_question",
    "answer_task_question",
    "approve_plan",
    "discard_plan",
    "resume_plan",
    "add_task",
    "update_task",
    "dispatch",
    "route_task",
    "cancel",
    "retry_attempt",
    "resume_checkpoint",
    "command",
    "create_run",
    "check_conflict",
    "recheck_conflict",
    "sync",
}


def authorize(db, request, settings, username):
    project_id = request.path_params.get("project_id")
    action = request.scope["route"].name
    read = request.method in ("GET", "HEAD")
    role = None
    if username == settings.username:
        role = "owner"
    elif project_id is None:
        if read and action in GLOBAL_READ:
            role = "member"
    else:
        grant = db.get(Membership, (project_id, username), with_for_update=not read)
        if grant and grant.project_id == project_id and grant.username == username:
            if grant.role == "owner":
                role = "owner"
            elif grant.role in ("operator", "viewer") and (
                (read and action in PROJECT_READ)
                or (read and grant.role == "operator" and action in ("repair_question", "task_question"))
                or (not read and grant.role == "operator" and action in PROJECT_OPERATE)
            ):
                role = grant.role
    if role is None:
        raise HTTPException(403, "Insufficient permissions")
    db.info["role"] = role
    db.info["admin"] = username == settings.username
    return username


def checks_revision(row):
    policy = [row.id, row.checks, row.setup or [], row.affected_ci, row.require_product_acceptance]
    return hashlib.sha256(json.dumps(policy, separators=(",", ":")).encode()).hexdigest()


def project_view(row, role):
    result = {**serialize(row), "role": role, "check_count": len(row.checks)}
    if role != "owner":
        result.pop("repository")
        result.pop("checks")
        result.pop("setup")
    else:
        result["checks_revision"] = checks_revision(row)
    return result


def visible_projects(db, user, settings):
    query = select(Project).order_by(Project.created_at, Project.id)
    if user == settings.username:
        return [project_view(row, "owner") for row in db.scalars(query)]
    return [
        project_view(row, role)
        for row, role in db.execute(
            query.add_columns(Membership.role).join(Membership).where(Membership.username == user)
        )
    ]


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["owner", "operator", "viewer"]


def register_permissions(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["projects"])

    @router.get("")
    def project_detail(project_id: str, db=DB, user=USER):
        return project_view(get_project(db, project_id), db.info["role"])

    @router.get("/members")
    def list_members(project_id: str, db=DB, user=USER):
        get_project(db, project_id)
        members = db.scalars(
            select(Membership).where(Membership.project_id == project_id).order_by(Membership.username)
        )
        return [
            {"username": settings.username, "role": "owner", "bootstrap": True},
            *[serialize(m) for m in members],
        ]

    @router.put("/members/{username}")
    def set_member(project_id: str, username: str, payload: Grant, db=DB, user=USER):
        get_project(db, project_id)
        if username == settings.username or username == user:
            raise Rejected("Cannot change the bootstrap owner or your own membership")
        account = db.get(Account, username, with_for_update=True)
        if not account or account.username != username:
            raise Rejected("Provision the account on the Factory host first")
        grant = db.get(Membership, (project_id, username), with_for_update=True)
        # Authorize takes a member lock before project mutations. Use the same
        # order here and serialize the grant change with worker admission.
        db.get(Project, project_id, with_for_update=True)
        if not grant:
            grant = Membership(project_id=project_id, username=username)
            db.add(grant)
        if grant.role != payload.role:
            audit(
                db,
                project_id,
                "member.granted",
                user,
                {"username": username, "previous": grant.role, "role": payload.role},
            )
            grant.role = payload.role
        db.flush()
        return serialize(grant)

    @router.delete("/members/{username}")
    def revoke_member(project_id: str, username: str, db=DB, user=USER):
        get_project(db, project_id)
        if username == settings.username or username == user:
            raise Rejected("Cannot remove the bootstrap owner or your own membership")
        grant = db.get(Membership, (project_id, username), with_for_update=True)
        if grant and grant.username == username:
            db.get(Project, project_id, with_for_update=True)
            audit(db, project_id, "member.revoked", user, {"username": username, "previous": grant.role})
            db.delete(grant)
        return {"ok": True}

    app.include_router(router)
