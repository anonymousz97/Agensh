"""Scoped, compare-and-swap policy revisions. Only workers probe native providers."""

from typing import get_args

from . import antigravity
from .agents import (
    Complexity,
    GlobalPolicyInput,
    Kind,
    PolicyInput,
    Role,
    Skill,
    policy,
    preview,
    routing_context,
)
from .domain import Rejected, audit, get_project, get_task
from .model_registry import registry, validate_choices
from .models import AgentPolicy, Control, Project
from .runs import scoped_run


def view(row, private):
    profiles = row.profiles
    if not private:
        profiles = {
            role: {k: v for k, v in values.items() if k != "instructions"}
            for role, values in profiles.items()
        }
    result = dict(version=row.version, profiles=profiles, rules=row.rules, created_at=row.created_at)
    if row.scope == "global":
        result["disabled_models"] = row.disabled_models
    if private:
        result["actor"] = row.actor
    return result


def save(db, payload, actor, project_id=None):
    if project_id is None:
        db.get(Control, 1, with_for_update=True)
    else:
        project = db.get(Project, project_id, with_for_update=True)
        if not project or project_id != project.id:
            raise Rejected("Project not found")
    scope = project_id or "global"
    previous = policy(db, scope)
    if previous.version != payload.version:
        raise Rejected("Agent settings changed. Reload before saving")
    data = payload.model_dump(exclude_none=True)
    changed = [
        p for role, p in payload.profiles.items() if data["profiles"][role] != previous.profiles.get(role)
    ]
    validate_choices(db, *changed)
    data.setdefault("disabled_models", [])
    data["version"] += 1
    row = AgentPolicy(scope=scope, actor=actor, **data)
    db.add(row)
    db.flush()
    if project_id:
        audit(db, project_id, "agents.updated", actor, {"version": row.version})
    return view(row, True)


def register_agents(app, DB, USER, settings):
    @app.get("/api/projects/{project_id}/agents")
    def project_agents(project_id: str, db=DB, user=USER):
        project = get_project(db, project_id)
        admin = user == settings.username
        return {
            "global": view(policy(db, "global"), admin),
            "project": view(policy(db, project.id), db.info["role"] == "owner"),
            "roles": get_args(Role),
            "kinds": get_args(Kind),
            "complexities": get_args(Complexity),
            "skills": get_args(Skill),
            "admin": admin,
            "registry": registry(db),
            "antigravity": antigravity.catalog(db) if admin else None,
        }

    @app.get("/api/projects/{project_id}/tasks/{task_id}/agent")
    def preview_agent(project_id: str, task_id: str, run_id: str | None = None, db=DB, user=USER):
        task = get_task(db, project_id, task_id)
        run = scoped_run(db, project_id, run_id) if run_id else None
        return {
            **preview(routing_context(db, project_id), task.agent, run, admin=db.info.get("admin")),
            "version": task.version,
        }

    @app.put("/api/projects/{project_id}/agents")
    def update_project_agents(project_id: str, payload: PolicyInput, db=DB, user=USER):
        return save(db, payload, user, project_id)

    @app.put("/api/agents")
    def update_global_agents(payload: GlobalPolicyInput, db=DB, user=USER):
        return save(db, payload, user)
