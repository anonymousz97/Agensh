"""Versioned, project-scoped routing decisions over pre-authorized Project Runs."""

import time
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import func, select

from . import claims, quota, routing
from .agents import Complexity, Kind, Role, Strict, policy
from .domain import ClaimCollision, Rejected, audit, get_project, get_task
from .gitops import redact
from .models import Attempt, Control, Project, QuotaPool, Run, present, serialize

Identifier = Annotated[str, StringConstraints(pattern="^[0-9a-f]{32}$")]
Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500, pattern=r"^[^\r\n\x00]+$")
]


class RouteInput(Strict):
    pool_id: Identifier
    version: int = Field(ge=1)
    revision: str = Field(pattern="^[0-9a-f]{64}$")
    expected_base_sha: str = Field(pattern="^[0-9a-f]{40}([0-9a-f]{24})?$")
    idempotency_key: str = Field(min_length=8, max_length=100)


class Acknowledgement(Strict):
    attempt_id: Identifier
    generation: Identifier
    reason: Reason


class RouteRule(Strict):
    run_id: Identifier
    role: Role | None = None
    kind: Kind | None = None
    complexity: Complexity | None = None


class PoolInput(Strict):
    id: Identifier | None = None
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\r\n\x00]+$")
    ]
    version: int = Field(ge=0)
    token_limit: int = Field(ge=1, le=2_000_000_000)
    reservation_tokens: int = Field(ge=1, le=2_000_000_000)
    max_workers: int = Field(ge=1, le=32)
    paused: bool
    rules: list[RouteRule] = Field(min_length=1, max_length=12)
    reason: Reason

    @model_validator(mode="after")
    def bounds(self):
        if self.reservation_tokens > self.token_limit:
            raise ValueError("Pool reservation exceeds the limit")
        if len({rule.run_id for rule in self.rules}) != len(self.rules):
            raise ValueError("Use each run only once")
        return self


def locked_project(db, project_id):
    project = db.get(Project, project_id, with_for_update=True)
    if not project or project.id != project_id:
        raise Rejected("Project not found")
    return project


def scoped_pool(db, project_id, pool_id):
    pool = db.get(QuotaPool, pool_id)
    if not pool or pool.project_id != project_id or pool.id != pool_id:
        raise Rejected("Quota pool not found in this project")
    return pool


def save_pool(db, project_id, payload, actor, capacity):
    locked_project(db, project_id)
    if payload.max_workers > capacity:
        raise Rejected("Pool worker limit exceeds host capacity")
    scope = QuotaPool.project_id == project_id
    if db.scalar(
        select(QuotaPool.id).where(scope, QuotaPool.name == payload.name, QuotaPool.id != payload.id)
    ):
        raise Rejected("Choose a unique name for the quota pool")
    if payload.id:
        pool = scoped_pool(db, project_id, payload.id)
        previous = serialize(pool)
    else:
        if db.scalar(select(func.count()).select_from(QuotaPool).where(scope)) >= 32:
            raise Rejected("Use an existing quota pool in this project")
        pool = QuotaPool(project_id=project_id, version=0)
        previous = None
    if pool.version != payload.version:
        raise Rejected("Quota policy changed. Refresh before saving")
    ids = [rule.run_id for rule in payload.rules]
    runs = db.scalars(
        select(Run).where(Run.project_id == project_id, Run.id.in_(ids)).order_by(Run.id).with_for_update()
    ).all()
    if {r.id for r in runs} != set(ids) or any(r.runtime == "checks" for r in runs):
        raise Rejected("Select agent runs from this project")
    if any(r.quota_pool_id and r.quota_pool_id != pool.id for r in runs):
        raise Rejected("A run already belongs to another pool")
    new = [r.id for r in runs if not r.quota_pool_id]
    if new and db.scalar(
        select(Attempt.id)
        .where(
            Attempt.project_id == project_id,
            Attempt.run_id.in_(new),
            Attempt.status.in_(("queued", "running", "unknown")),
        )
        .limit(1)
    ):
        raise Rejected("Drain or reconcile outstanding assignments before enrolling a run")
    if any(routing.delivery_policy(r) != routing.delivery_policy(runs[0]) for r in runs):
        raise Rejected("Use matching workflows, recovery, delivery targets, setup and acceptance commands")
    for key, value in payload.model_dump(exclude={"id", "version", "reason"}, exclude_none=True).items():
        setattr(pool, key, value)
    pool.version += 1
    pool.updated_at = time.time()
    db.add(pool)
    db.flush()
    # Removing an option from automatic selection must never remove its budget gate.
    for run in runs:
        run.quota_pool_id = pool.id
    audit(
        db,
        project_id,
        "routing.updated",
        actor,
        dict(previous=previous, policy=serialize(pool), reason=redact(payload.reason), enrolled=new),
    )
    db.flush()
    return serialize(pool)


def register_routing(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["routing"])

    @router.get("/routing")
    def project_routing(project_id: str, summary: bool = False, db=DB, user=USER):
        project = get_project(db, project_id)
        query = select(QuotaPool).where(QuotaPool.project_id == project.id).order_by(QuotaPool.name)
        if summary:
            return {"pools": [{"id": p.id, "name": p.name} for p in db.scalars(query)]}
        result = []
        configured = set()
        pools = db.scalars(query).all()
        states = quota.balances(db, project.id, pools)
        for pool in pools:
            state = states[pool.id]
            missing = quota.unresolved_claims(db, pool) if state["unresolved"] else []
            result.append(dict(**serialize(pool), balance=state, unresolved=missing))
            configured.update(rule["run_id"] for rule in pool.rules)
        # Always show configured choices even when they fall outside the recent run page.
        runs = select(Run).where(Run.project_id == project.id, Run.runtime != "checks")
        recent = runs.order_by(Run.created_at.desc(), Run.id.desc()).limit(100)
        choices = {r.id: r for r in db.scalars(recent)}
        if extra := configured - choices.keys():
            choices.update({r.id: r for r in db.scalars(runs.where(Run.id.in_(extra)))})
        providers = quota.ProviderEvidence(db)
        disabled = set(policy(db, "global").disabled_models) if configured else set()

        def provider_hold(run):
            if run.id not in configured or not run.model:
                return None
            if run.model in disabled:
                return "model_disabled"
            return providers.hold(run, run.runtime, {"model": run.model, "effort": run.effort})

        options = [
            dict(
                id=r.id,
                name=r.name,
                quota_pool_id=r.quota_pool_id,
                runtime=r.runtime,
                state=r.state,
                model=r.model,
                workflow=r.workflow,
                delivery=r.delivery,
                auto_recover=r.auto_recover,
                hold=routing.eligible(project, r) or provider_hold(r),
            )
            for r in choices.values()
        ]
        return dict(pools=result, runs=options, max_workers=settings.max_workers, observed_at=time.time())

    @router.put("/routing")
    def update_routing(project_id: str, payload: PoolInput, db=DB, user=USER):
        return save_pool(db, project_id, payload, user, settings.max_workers)

    @router.post("/routing/{pool_id}/acknowledge")
    def acknowledge_metering(project_id: str, pool_id: str, payload: Acknowledgement, db=DB, user=USER):
        locked_project(db, project_id)
        quota.acknowledge(db, scoped_pool(db, project_id, pool_id), payload, user)
        return {"ok": True}

    @router.get("/tasks/{task_id}/route")
    def preview_route(
        project_id: str, task_id: str, pool_id: str = Query(pattern="^[0-9a-f]{32}$"), db=DB, user=USER
    ):
        project = get_project(db, project_id)
        task = get_task(db, project_id, task_id)
        return routing.choose(db, settings, project, task, scoped_pool(db, project_id, pool_id))

    @router.post("/tasks/{task_id}/route", status_code=202)
    def route_task(project_id: str, task_id: str, payload: RouteInput, db=DB, user=USER):
        db.get(Control, 1, with_for_update=True)
        project = locked_project(db, project_id)
        task = get_task(db, project_id, task_id)
        pool = scoped_pool(db, project_id, payload.pool_id)
        try:
            row = routing.dispatch(db, settings, project, task, pool, payload, user)
        except ClaimCollision as error:
            return claims.reject(db, error.attempt, payload, user)
        return present(db, row)

    app.include_router(router)
