"""Project and run budget decisions are versioned and owner-only."""

import time

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from .budget import Action, Budgets, Mode, allocation, balance, forecast, validate
from .domain import Rejected, audit, get_project
from .models import Project, serialize
from .runs import scoped_run


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int = Field(ge=0)
    reason: str = Field(min_length=5, max_length=500)
    token_limit: int = Field(ge=0, le=2_000_000_000)

    @field_validator("reason")
    @classmethod
    def single_line(cls, value):
        if any(c in value for c in "\0\r\n"):
            raise ValueError("Expected a single-line reason")
        return value


class RunDecision(Decision):
    # A zero or missing form value alone must never remove an existing cap.
    remove_limit: bool = Field(default=False, strict=True)


class AllocationInput(Decision):
    mode: Mode = "soft"
    reservation_tokens: int = Field(ge=0, le=2_000_000_000)
    max_workers: int = Field(ge=0, le=32)
    on_exhaustion: Action = "pause"


def register_budget_routes(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["budget"])

    @router.get("/budget")
    def project_budget(
        project_id: str,
        run_id: str | None = Query(default=None, min_length=1, max_length=32),
        db=DB,
        user=USER,
    ):
        get_project(db, project_id)
        run = scoped_run(db, project_id, run_id) if run_id else None
        policy = allocation(db, project_id)
        scopes = {name: entry.public() for name, entry in Budgets(db).balances(policy, run, unlimited=True)}
        if user != settings.username:
            scopes["factory"] = {key: scopes["factory"][key] for key in ("limit", "warning")}
        return dict(
            mode="soft", strict_supported=False, observed_at=time.time(), policy=serialize(policy), **scopes
        )

    @router.put("/budget")
    def set_budget(project_id: str, payload: AllocationInput, db=DB, user=USER):
        validate(payload.mode, payload.token_limit, payload.reservation_tokens)
        if payload.max_workers > settings.max_workers:
            raise Rejected("Project worker limit exceeds host capacity")
        if not db.scalar(select(Project).where(Project.id == project_id).with_for_update()):
            raise Rejected("Project not found")
        policy = allocation(db, project_id, create=True)
        if policy.version != payload.version:
            raise Rejected("Budget was updated by another owner. Refresh before editing")
        before = serialize(policy)
        for k in ("token_limit", "reservation_tokens", "on_exhaustion", "max_workers"):
            setattr(policy, k, getattr(payload, k))
        policy.version += 1
        audit(
            db,
            project_id,
            "budget.updated",
            user,
            dict(previous=before, policy=serialize(policy), reason=payload.reason),
        )
        db.flush()
        return serialize(policy)

    @router.put("/runs/{run_id}/budget")
    def increase_budget(project_id: str, run_id: str, payload: RunDecision, db=DB, user=USER):
        db.scalar(select(Project).where(Project.id == project_id).with_for_update())
        run = scoped_run(db, project_id, run_id, lock=True)
        if run.version != payload.version or run.state != "paused" or run.desired_state != "paused":
            raise Rejected("Refresh and wait for the run to be paused")
        if not run.token_limit:
            raise Rejected("This run already has no token limit")
        if payload.remove_limit:
            if payload.token_limit != 0:
                raise Rejected("Removing the run limit requires a zero token limit")
        else:
            if payload.token_limit <= run.token_limit:
                raise Rejected("Specify a new finite, higher run limit")
            needed = forecast(allocation(db, project_id), run, run.runtime)
            if not balance(db, payload.token_limit, project_id, run_id).fits(needed):
                raise Rejected("The proposed limit leaves no room for the next admission")
        previous = run.token_limit
        run.token_limit = payload.token_limit
        run.version += 1
        audit(
            db,
            project_id,
            "run.budget_limit_removed" if payload.remove_limit else "run.budget_increased",
            user,
            dict(
                run_id=run.id,
                version=run.version,
                previous_limit=previous,
                token_limit=run.token_limit,
                reason=payload.reason,
            ),
        )
        return dict(run_id=run.id, version=run.version, token_limit=run.token_limit)

    app.include_router(router)
