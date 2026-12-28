"""An opt-in fourth admission scope, shared across a project's enrolled runs."""

import time

from sqlalchemy import and_, case, func, or_, select

from . import antigravity, availability
from .budget import Balance, forecast
from .domain import Rejected, audit
from .gitops import redact
from .model_registry import observation
from .models import Attempt, QuotaClaim, QuotaPool, Usage, WorkerSnapshot
from .repairs import AGENTS


def pool_for(db, run):
    if not run or not run.quota_pool_id:
        return None
    pool = db.get(QuotaPool, run.quota_pool_id)
    if not pool or pool.id != run.quota_pool_id or pool.project_id != run.project_id:
        raise Rejected("Quota pool does not belong to this run")
    return pool


def amount(policy, run, runtime, pool):
    value = forecast(policy, run, runtime)
    return max(value, pool.reservation_tokens) if pool and runtime in (*AGENTS, "auto") else value


class ProviderEvidence:
    """Share a single provider snapshot within one report or admission transaction."""

    def __init__(self, db):
        self.db = db
        self.observations = {}

    def read(self, provider):
        if provider not in self.observations:
            memory = self.db.get(WorkerSnapshot, availability.DENIALS[provider])
            if provider == availability.ANTIGRAVITY:
                catalog, samples = antigravity.catalog(self.db), {}
            else:
                snapshot = self.db.get(WorkerSnapshot, provider)
                catalog, samples = observation(self.db), snapshot.samples if snapshot else {}
            self.observations[provider] = (catalog, samples, memory.samples if memory else {})
        return self.observations[provider]

    def hold(self, run, runtime, spec):
        """Smart selection and pooled admissions require positive, recent evidence."""
        model = spec.get("model")
        if not model:
            return "model_unknown"
        provider = availability.ANTIGRAVITY if runtime == "antigravity" else availability.CODEX
        catalog, samples, memory = self.read(provider)
        denied = memory.get(run.id, {})
        if catalog["status"] != "ready":
            return "harness_unavailable"
        if runtime == "antigravity":
            profile = next((p for p in catalog["profiles"] if p["name"] == run.mgy_profile), None)
            if not profile or not any(m["id"] == model for m in profile["models"]):
                return "model_unavailable"
            entries = availability.matching(profile.get("quotas", []), model)
            shared = availability.profile_denials(memory, run.mgy_profile, model)
            if availability.limits(entries, {**shared, **denied}):
                return "quota_exhausted"
            if not entries or not all(q.get("remaining", 0) > 0 for q in entries):
                return "quota_unknown"
        else:
            if not any(
                m["id"] == model and (not spec.get("effort") or spec["effort"] in m.get("efforts", []))
                for m in catalog["models"]
            ):
                return "model_unavailable"
            if "quota" not in samples:
                return "provider_check"
            allowed = (samples["quota"] or {}).get("allowed")
            if allowed is False or denied:
                return "quota_exhausted"
            if allowed is not True:
                return "quota_unknown"
        return None


def claims(project_id, pool_ids):
    """One row per grant. Do not join proxy final evaluations or a different lease."""
    # Keep the lookup on ix_usage_attempt_id. Joining on project and run as
    # well makes SQLite scan the entire run once per grant on fresh databases.
    # Apply both scope checks to every aggregate, including missing usage.
    scoped = and_(Usage.project_id == project_id, Usage.run_id == Attempt.run_id)
    tokens = case((scoped, Usage.input_tokens + Usage.output_tokens))
    total = func.count(case((scoped, Usage.id)))
    fields = (
        QuotaClaim.pool_id,
        Attempt.id,
        Attempt.generation,
        Attempt.run_id,
        Attempt.reservation_tokens,
        Attempt.status,
        QuotaClaim.launched_at,
        QuotaClaim.acknowledged_at,
    )
    return (
        select(
            *fields,
            func.count(tokens).label("measured"),
            func.coalesce(func.sum(tokens), 0).label("spent"),
            (total - func.count(tokens)).label("gaps"),
            func.max(case((Attempt.telemetry_error.is_not(None), 1), else_=0)).label("error"),
        )
        .select_from(QuotaClaim)
        .join(Attempt, and_(QuotaClaim.attempt_id == Attempt.id, QuotaClaim.generation == Attempt.generation))
        .outerjoin(
            Usage,
            and_(
                Usage.attempt_id == Attempt.id,
                Usage.generation == Attempt.generation,
                Usage.final_evaluation.is_(False),
            ),
        )
        .where(QuotaClaim.pool_id.in_(pool_ids), Attempt.project_id == project_id)
        .group_by(*fields)
        .subquery()
    )


def flags(c):
    active = c.status.in_(("running", "unknown"))
    missing = and_(~active, c.launched_at.is_not(None), or_(c.gaps > 0, c.error > 0, c.measured == 0))
    return active, missing, and_(missing, c.acknowledged_at.is_(None))


def balances(db, project_id, pools):
    if not pools:
        return {}
    ids = [pool.id for pool in pools]
    ledger = claims(project_id, ids)
    c = ledger.c
    active, missing, unresolved = flags(c)
    remaining = case((c.reservation_tokens > c.spent, c.reservation_tokens - c.spent), else_=0)
    records = db.execute(
        select(
            QuotaPool.id,
            func.sum(c.spent).label("used"),
            func.sum(c.measured).label("measured"),
            func.sum(case((active, 1), else_=0)).label("active"),
            func.sum(case((and_(active, or_(c.gaps > 0, c.error > 0)), 1), else_=0)).label("degraded"),
            func.sum(case((active, remaining), else_=0)).label("reserved"),
            func.sum(case((missing, 1), else_=0)).label("missing"),
            func.sum(case((missing, remaining), else_=0)).label("unconfirmed"),
            func.sum(case((unresolved, 1), else_=0)).label("unresolved"),
        )
        .select_from(QuotaPool)
        .outerjoin(ledger, QuotaPool.id == c.pool_id)
        .where(QuotaPool.project_id == project_id, QuotaPool.id.in_(ids))
        .group_by(QuotaPool.id)
    )
    by_id = {row.id: row._mapping for row in records}
    return {pool.id: summary(pool, by_id[pool.id]) for pool in pools}


def balance(db, pool):
    return balances(db, pool.project_id, [pool])[pool.id]


def summary(pool, values):
    data = {key: int(value or 0) for key, value in values.items() if key != "id"}
    held = data["reserved"] + data["unconfirmed"]
    state = Balance(pool.token_limit, data["used"], held, data["missing"]).public()
    if not data["measured"]:
        data["used"] = None
    return {**state, **data}


def unresolved_claims(db, pool):
    c = claims(pool.project_id, [pool.id]).c
    query = (
        select(c.id, c.run_id, c.generation, c.reservation_tokens).where(flags(c)[2]).order_by(c.id).limit(32)
    )
    return [dict(row._mapping) for row in db.execute(query)]


def acknowledge(db, pool, payload, actor):
    c = claims(pool.project_id, [pool.id]).c
    entry = db.execute(
        select(c).where(flags(c)[2], c.id == payload.attempt_id, c.generation == payload.generation)
    ).one_or_none()
    if not entry:
        raise Rejected("Only an unresolved, stopped assignment can be acknowledged")
    claim = db.get(QuotaClaim, entry.id, with_for_update=True)
    claim.acknowledged_at = time.time()
    audit(
        db,
        pool.project_id,
        "routing.metering_acknowledged",
        actor,
        dict(
            pool_id=pool.id,
            run_id=entry.run_id,
            generation=entry.generation,
            reservation_tokens=entry.reservation_tokens,
            reason=redact(payload.reason),
        ),
        entry.id,
    )


def block(pool, state, *, reserve=None):
    if pool.paused:
        return "pool_paused"
    if state["unresolved"] or state["degraded"]:
        return "pool_metering"
    if state["warning"] == "exhausted":
        return "pool_budget"
    if reserve is not None:
        if state["active"] >= pool.max_workers:
            return "pool_capacity"
        if state["available"] < reserve:
            return "pool_budget"
    return None


class Quotas:
    """Per admission transaction only. Runner holds Control then Project locks."""

    def __init__(self, db):
        self.db = db
        self.states = {}
        self.providers = ProviderEvidence(db)

    def state(self, pool):
        if pool.id not in self.states:
            self.states[pool.id] = balance(self.db, pool)
        return self.states[pool.id]

    def hold(self, row, run, reserve):
        if row.runtime not in AGENTS or not (pool := pool_for(self.db, run)):
            return None
        reason = block(pool, self.state(pool), reserve=reserve)
        reason = reason or self.providers.hold(run, row.runtime, row.agent_profile or {})
        return {"reason": reason} if reason else None


def grant(db, row, run):
    if row.runtime in AGENTS and (pool := pool_for(db, run)):
        db.add(QuotaClaim(attempt_id=row.id, generation=row.generation, pool_id=pool.id))


def did_not_start(db, row):
    claim = db.get(QuotaClaim, row.id, with_for_update=True)
    if claim and claim.generation == row.generation:
        claim.launched_at = None


def launch_hold(db, row, run, *, mark=False):
    if not (pool := pool_for(db, run)):
        return None
    claim = db.get(QuotaClaim, row.id)
    if not claim or claim.pool_id != pool.id or claim.generation != row.generation:
        return "pool_lease"
    reason = block(pool, balance(db, pool)) or ProviderEvidence(db).hold(
        run, row.runtime, row.agent_profile or {}
    )
    if not reason and mark and not claim.launched_at:
        # Commit intent before spawning. A crash in the handoff window is not proof of zero use.
        claim.launched_at = time.time()
    return reason
