"""Project-scoped HTTP run controls; execution belongs to the runner."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from . import antigravity, preparation
from .agents import Effort, ModelId, Runtime, policy
from .budget import Action, Mode, allocation, forecast, validate
from .domain import Rejected, audit, get_project
from .model_registry import validate_choices
from .models import Run, RunCommand, present
from .runs import request_action, scoped_run, used_tokens


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    runtime: Runtime = "agensh"
    harness: Literal["codex", "antigravity"] | None = None
    mgy_profile: str | None = Field(default=None, max_length=64)
    delivery: Literal["local", "gitea", "github"] = "local"
    workflow: Literal["manual", "verified", "integrated", "parallel", "adaptive"] = "manual"
    auto_recover: bool = False
    grace_seconds: int = Field(default=60, ge=0, le=3600)
    workers: int = Field(default=1, ge=1, le=32)
    timeout: int | None = Field(default=None, ge=1, le=86400)
    duration: int | None = Field(default=None, ge=1, le=604800)
    token_limit: int = Field(default=0, ge=0, le=2_000_000_000)
    budget_mode: Mode = "soft"
    reservation_tokens: int = Field(default=0, ge=0, le=2_000_000_000)
    on_exhaustion: Action = "pause"
    model: ModelId | None = None
    effort: Effort | None = None

    @field_validator("name")
    @classmethod
    def single_line(cls, value):
        if value is not None and (not value.strip() or any(c in value for c in "\r\n\0")):
            raise ValueError("Expected a nonempty single-line value")
        return value.strip() if value is not None else None


class RunAction(BaseModel):
    action: Literal["preflight", "start", "pause", "resume", "renew", "stop"]
    version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=100)


def register_run_routes(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}/runs", tags=["runs"])

    @router.get("")
    def list_runs(project_id: str, db=DB, user=USER):
        get_project(db, project_id)
        return [
            {**present(db, row), "used_tokens": used_tokens(db, row.id)}
            for row in db.scalars(
                select(Run).where(Run.project_id == project_id).order_by(Run.created_at.desc()).limit(100)
            )
        ]

    @router.post("", status_code=201)
    def create_run(project_id: str, payload: RunInput, db=DB, user=USER):
        project = get_project(db, project_id)
        if payload.workflow != "manual" and payload.runtime == "checks":
            raise Rejected("Independent verification requires a run with an agent")
        if payload.runtime == "checks" and (payload.model or payload.effort):
            raise Rejected("Checks-only runs do not use models")
        if project.require_pr and payload.delivery == "local":
            raise Rejected("Project policy requires a PR run")
        github = None
        if payload.delivery == "github":
            if not project.github_config:
                raise Rejected("Enable GitHub delivery for this project before creating a run")
            github = {**project.github_config, "base_branch": project.base_branch}
        if payload.workers > settings.max_workers:
            raise Rejected("Run workers exceed configured host capacity")
        if not project.checks:
            raise Rejected("Configure acceptance commands before creating a run")
        provider = "antigravity" if payload.runtime == "antigravity" else "codex"
        if payload.harness and payload.harness != provider:
            raise Rejected("Harness must match the run runtime")
        if provider == "antigravity":
            if user != settings.username:
                raise HTTPException(403, "Only the Factory administrator can select a worker profile")
            if payload.effort or payload.model in policy(db, "global").disabled_models:
                raise Rejected("Choose an enabled Antigravity variant without a Codex effort override")
            antigravity.require_model(antigravity.catalog(db), payload.mgy_profile, payload.model)
        else:
            if payload.mgy_profile is not None:
                raise Rejected("Only Antigravity runs accept a profile")
            validate_choices(db, payload)
        amount = forecast(allocation(db, project_id), payload, payload.runtime)
        validate(payload.budget_mode, payload.token_limit, max(amount, payload.reservation_tokens))
        timeout = payload.timeout or preparation.timings(db, project_id)["timeout"]
        row = Run(
            project_id=project_id,
            setup=project.setup if payload.delivery == "local" else None,
            github_config=github,
            require_product_acceptance=project.require_product_acceptance,
            timeout=timeout,
            duration=payload.duration or preparation.duration(timeout),
            checks=list(project.checks),
            affected_ci=project.affected_ci,
            harness=provider,
            **payload.model_dump(exclude={"budget_mode", "harness", "timeout", "duration"}),
        )
        db.add(row)
        db.flush()
        audit(db, project_id, "run.created", user, {"run_id": row.id, "runtime": row.runtime})
        return present(db, row)

    @router.post("/{run_id}/commands", status_code=202)
    def command(project_id: str, run_id: str, payload: RunAction, db=DB, user=USER):
        if payload.action == "renew" and db.info.get("role") != "owner":
            raise HTTPException(status_code=403, detail="Only the project owner may renew an expired run")
        return present(
            db,
            request_action(
                db, project_id, run_id, payload.action, payload.version, payload.idempotency_key, user
            ),
        )

    @router.get("/{run_id}/commands")
    def commands(project_id: str, run_id: str, db=DB, user=USER):
        scoped_run(db, project_id, run_id)
        return [
            present(db, row)
            for row in db.scalars(
                select(RunCommand)
                .where(RunCommand.run_id == run_id)
                .order_by(RunCommand.created_at.desc())
                .limit(100)
            )
        ]

    app.include_router(router)
