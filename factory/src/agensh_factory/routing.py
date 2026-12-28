"""Compare approved runs before enqueue. An accepted outbox command is never rerouted."""

import hashlib
import json
import time

from sqlalchemy import func, select

from . import quota
from .agents import choose_role, resolve_agent, routing_context
from .budget import allocation
from .domain import Rejected, audit, enqueue, ensure_unclaimed
from .gitops import mirror_path
from .models import Attempt, Run, Task
from .readiness import mirror_base_sha
from .repairs import AGENTS
from .scheduler import Admission


def delivery_policy(run):
    """Fallback cannot change the verification path, repository or acceptance commands."""
    return (
        run.workflow,
        run.delivery,
        run.checks,
        run.setup or [],
        run.github_config,
        run.auto_recover,
        run.affected_ci,
        run.require_product_acceptance,
    )


def eligible(project, run):
    if run.state != "running" or run.desired_state != "running":
        return "run_inactive"
    if run.deadline_at is None or run.deadline_at <= time.time():
        return "run_expired"
    if not project.checks or project.checks != run.checks or (project.require_pr and run.delivery == "local"):
        return "policy_changed"
    if run.delivery == "local" and (project.setup or []) != (run.setup or []):
        return "policy_changed"
    if run.delivery == "github":
        from .github_forge import enabled

        try:
            enabled(project, run)
        except Rejected:
            return "policy_changed"
    return None


def pending(db, pool, policy):
    """Forecast pressure only. A queued attempt owns neither tokens nor a worker slot."""
    query = (
        select(Run.id, Run.reservation_tokens, func.count(Attempt.id))
        .join(Attempt, Attempt.run_id == Run.id)
        .where(
            Run.project_id == pool.project_id,
            Run.quota_pool_id == pool.id,
            Run.state == "running",
            Run.desired_state == "running",
            Attempt.project_id == pool.project_id,
            Attempt.status == "queued",
            Attempt.runtime.in_(AGENTS),
            Attempt.cancel_requested.is_(False),
        )
        .group_by(Run.id, Run.reservation_tokens)
    )
    counts = {}
    forecast = 0
    for run_id, reserve, count in db.execute(query):
        counts[run_id] = count
        forecast += count * max(reserve, pool.reservation_tokens, policy.reservation_tokens)
    return counts, forecast


def option(context, run, task, candidate, scheduler):
    agent = task.agent or {}
    if agent.get("model") and run.model and agent["model"] != run.model:
        return "task_override"
    if run.runtime == "antigravity" and (agent.get("effort") or agent.get("model")):
        return "task_override"
    try:
        role, spec = resolve_agent(context, agent, run, run.runtime)
    except Rejected:
        return "profile_unavailable"
    if (agent.get("model") or run.model) and spec.get("fallback_reason"):
        return "model_unavailable"
    candidate.update(
        runtime=spec["runtime"],
        model=spec["model"],
        provider=spec["provider"],
        effort=spec["effort"],
        model_source=spec["model_source"],
        permissions=spec["permissions"],
        agent_revision=spec["revision"],
        fallback_reason=spec.get("fallback_reason"),
        requested_model=spec["requested_model"],
    )
    row = Attempt(
        project_id=run.project_id,
        run_id=run.id,
        runtime=spec["runtime"],
        agent_role=role,
        agent_profile=spec,
        status="queued",
    )
    if reason := scheduler.reason(row):
        return reason
    if run.workflow != "manual":
        try:
            _, tester = resolve_agent(context, {"role": "tester"}, run, run.runtime, verifying=True)
        except Rejected:
            return "tester_unavailable"
        candidate.update(tester_model=tester["model"], tester_revision=tester["revision"])
        if scheduler.quotas.providers.hold(run, tester["runtime"], tester):
            return "tester_unavailable"
    return None


def choose(db, settings, project, task, pool):
    if task.plan_id or task.status not in ("backlog", "ready", "failed", "cancelled"):
        raise Rejected("Smart routing requires an unassigned standalone task")
    context = routing_context(db, project.id)
    selection = {"kind": "general", "complexity": "normal", **(task.agent or {})}
    role, source = choose_role(selection, context[1], context[0])
    selection["role"] = role
    scheduler = Admission(db, settings.max_workers, settings)
    policy = allocation(db, project.id)
    state = scheduler.quotas.state(pool)
    counts, pressure = pending(db, pool, policy)
    ids = [rule["run_id"] for rule in pool.rules]
    runs = {
        r.id: r
        for r in db.scalars(
            select(Run).where(Run.id.in_(ids), Run.project_id == project.id, Run.quota_pool_id == pool.id)
        )
    }
    if runs.keys() != set(ids) or any(
        delivery_policy(r) != delivery_policy(runs[ids[0]]) for r in runs.values()
    ):
        raise Rejected("Run membership or delivery policy changed. Review this pool")
    sha = mirror_base_sha(mirror_path(settings, project), project.base_branch)
    blocked = task.dependencies and db.scalar(
        select(func.count())
        .select_from(Task)
        .where(
            Task.project_id == project.id,
            Task.id.in_(task.dependencies),
            Task.status == "done",
            Task.accepted_attempt_id.is_not(None),
        )
    ) != len(task.dependencies)
    candidates = []
    chosen = None
    for rule in pool.rules:
        run = runs[rule["run_id"]]
        reserve = quota.amount(policy, run, run.runtime, pool)
        candidate = dict(
            run_id=run.id,
            name=run.name,
            run_version=run.version,
            rule=rule,
            runtime=run.runtime,
            model=run.model,
            reservation_tokens=reserve,
        )
        if any(rule[key] != selection[key] for key in ("kind", "complexity", "role") if key in rule):
            reason = "rule_mismatch"
        elif blocked:
            reason = "dependencies"
        elif not sha:
            reason = "mirror_unknown"
        else:
            reason = eligible(project, run) or option(context, run, task, candidate, scheduler)
        if not reason and counts.get(run.id, 0) + scheduler.runs[run.id] >= run.workers:
            reason = "run_queued"
        if not reason and (
            state["active"] + sum(counts.values()) >= pool.max_workers
            or state["available"] < pressure + reserve
        ):
            reason = "pool_queued"
        if not reason and chosen is None:
            chosen = run.id
        candidate["reason"] = reason
        candidates.append(candidate)
    decision = dict(
        project_id=project.id,
        task_id=task.id,
        version=task.version,
        base_sha=sha,
        pool_id=pool.id,
        pool_name=pool.name,
        pool_version=pool.version,
        role=role,
        role_source=source,
        kind=selection["kind"],
        complexity=selection["complexity"],
        selected=chosen,
        candidates=candidates,
        workflow=runs[ids[0]].workflow,
        affected_ci=runs[ids[0]].affected_ci,
        require_product_acceptance=runs[ids[0]].require_product_acceptance,
        delivery=runs[ids[0]].delivery,
        github_repo=(runs[ids[0]].github_config or {}).get("repo"),
        base_branch=project.base_branch,
    )
    revision = hashlib.sha256(json.dumps(decision, sort_keys=True).encode()).hexdigest()
    return dict(**decision, revision=revision, observed_at=time.time(), balance=state)


def dispatch(db, settings, project, task, pool, payload, actor):
    previous = db.scalar(
        select(Attempt).where(
            Attempt.project_id == project.id,
            Attempt.task_id == task.id,
            Attempt.idempotency_key == payload.idempotency_key,
        )
    )
    if previous:
        receipt = previous.routing or {}
        if (
            previous.requested_by != actor
            or previous.request_version != payload.version
            or receipt.get("revision") != payload.revision
            or receipt.get("pool_id") != pool.id
            or receipt.get("base_sha") != payload.expected_base_sha
        ):
            raise Rejected("This key belongs to a different assignment or actor")
        return previous
    ensure_unclaimed(db, task)
    decision = choose(db, settings, project, task, pool)
    if (
        not decision["selected"]
        or decision["revision"] != payload.revision
        or decision["base_sha"] != payload.expected_base_sha
    ):
        raise Rejected("Routing changed. Review the current recommendation before dispatch")
    selected = next(c for c in decision["candidates"] if c["run_id"] == decision["selected"])
    run = db.get(Run, selected["run_id"])
    row = enqueue(
        db,
        project.id,
        task.id,
        payload.version,
        run.runtime,
        payload.idempotency_key,
        actor,
        run.id,
        selected["agent_revision"],
        expected_base_sha=payload.expected_base_sha,
        settings=settings,
    )
    row.routing = decision
    # Return the stored receipt on the first response too. MySQL JSON may round
    # fractional seconds differently from the in-memory representation.
    db.flush()
    db.refresh(row, attribute_names=["routing"])
    audit(
        db,
        project.id,
        "routing.selected",
        actor,
        dict(
            task_id=task.id, pool_id=pool.id, version=pool.version, run_id=run.id, revision=payload.revision
        ),
        row.id,
    )
    return row
