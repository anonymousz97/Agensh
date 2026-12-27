"""Durable run commands and observed state; requested actions are never optimistic success."""

import time

from sqlalchemy import func, select, update

from .budget import Budgets, allocation, request_stop
from .domain import Rejected, audit, get_project
from .models import Allocation, Attempt, Run, RunCommand, Usage


def scoped_run(db, project_id, run_id, lock=False):
    query = select(Run).where(Run.id == run_id, Run.project_id == project_id)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise Rejected("Run not found in this project")
    return row


def used_tokens(db, run_id):
    return int(
        db.scalar(
            select(func.coalesce(func.sum(Usage.input_tokens + Usage.output_tokens), 0)).where(
                Usage.run_id == run_id, Usage.final_evaluation.is_(False)
            )
        )
    )


def request_action(db, project_id, run_id, action, version, key, actor):
    from .models import Project

    get_project(db, project_id)
    project = db.execute(
        select(Project)
        .where(Project.id == project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    row = scoped_run(db, project_id, run_id, lock=True)
    previous = db.scalar(
        select(RunCommand).where(RunCommand.run_id == run_id, RunCommand.idempotency_key == key)
    )
    if previous:
        if previous.action != action:
            raise Rejected("Idempotency key already belongs to another action")
        return previous
    allowed = {
        "preflight": {"draft"},
        "start": {"draft", "failed"},
        "pause": {"running", "starting"},
        "resume": {"paused"},
        "renew": {"stopped"},
        "stop": {"failed", "checking", "draft", "starting", "running", "pausing", "paused", "blocked"},
    }
    if row.version != version or row.state not in allowed[action]:
        raise Rejected("Run state/revision changed; refresh before controlling it")
    now = time.time()
    changes = {}
    if action == "renew":
        # Reopen only the clock. Keep the original run, budget, assignments and all
        # evidence. No implicit retries of a receiver which may have run already.
        if (
            db.info.get("role") != "owner"
            or row.delivery != "local"
            or row.desired_state != "stopped"
            or row.reason != "deadline"
            or row.deadline_at is None
            or now < row.deadline_at
            or row.ended_at is None
            or row.prepare_token
            or project.require_pr
            or project.checks != row.checks
            or (project.setup or []) != (row.setup or [])
            or db.scalar(
                select(Attempt.id)
                .where(
                    Attempt.run_id == row.id,
                    Attempt.status.in_(("queued", "running", "unknown", "accepting")),
                )
                .limit(1)
            )
        ):
            raise Rejected("Renewal requires an expired, reconciled local run and the same acceptance policy")
        changes = dict(renewed_at=now, ended_at=None)
    if action in ("start", "resume", "renew"):
        if action != "renew" and row.deadline_at is not None and now >= row.deadline_at:
            raise Rejected("Run deadline elapsed; create a new run")
        Budgets(db).ensure_open(allocation(db, project_id), row, row.runtime)
    desired, observed = {
        "preflight": ("draft", "checking"),
        "start": ("running", "starting"),
        "resume": ("running", "starting"),
        "renew": ("running", "starting"),
        "pause": ("paused", "pausing"),
        "stop": ("stopped", "stopping"),
    }[action]
    updated = db.execute(
        update(Run)
        .where(Run.id == row.id, Run.version == version)
        .values(
            version=version + 1,
            desired_state=desired,
            state=observed,
            reason="operator" if action == "stop" else None,
            grace_until=now + row.grace_seconds if action == "pause" else None,
            **changes,
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        raise Rejected("Concurrent run command; refresh")
    if row.prepare_token is None and (row.checkpoint or {}).get("phase") == "provider_retry":
        row.prepare_until = None
    command = RunCommand(run_id=run_id, action=action, idempotency_key=key, version=version + 1, actor=actor)
    db.add(command)
    db.flush()
    audit(
        db,
        project_id,
        "run.command_requested",
        actor,
        {"run_id": run_id, "command_id": command.id, "action": action},
    )
    return command


def reconcile(db, settings, now=None):
    now = time.time() if now is None else now
    budgets = Budgets(db)
    for attempt in db.scalars(
        select(Attempt)
        .join(Allocation, Allocation.project_id == Attempt.project_id)
        .where(
            Allocation.on_exhaustion == "stop",
            Attempt.run_id.is_(None),
            Attempt.status.in_(["running", "queued"]),
            Attempt.cancel_requested.is_(False),
        )
    ):
        policy = allocation(db, attempt.project_id)
        if decision := budgets.decision(policy, None):
            request_stop(db, attempt, decision[1])
    for row in db.scalars(
        select(Run).where(Run.state.not_in(["stopped", "failed"])).order_by(Run.id).with_for_update()
    ):
        old = row.state
        row.heartbeat_at = now
        if row.desired_state == "draft":
            settle(db, row, now)
            continue
        live = list(
            db.scalars(
                select(Attempt).where(
                    Attempt.run_id == row.id,
                    Attempt.status.in_(["queued", "running", "unknown", "accepting"]),
                )
            )
        )
        if row.desired_state != "stopped":
            if row.deadline_at is not None and now >= row.deadline_at:
                row.desired_state, row.reason = "stopped", "deadline"
            elif row.desired_state == "running" or any(a.status == "running" for a in live):
                decision = budgets.decision(allocation(db, row.project_id), row)
                if decision:
                    row.desired_state, row.reason = decision
        if row.desired_state == "stopped":
            for attempt in live:
                if attempt.status == "accepting":
                    continue
                if row.reason and row.reason.endswith("tokens"):
                    request_stop(db, attempt, row.reason)
                else:
                    attempt.cancel_requested = True
            pending = row.prepare_token or (
                row.delivery == "gitea" and (row.checkpoint or {}).get("phase") != "offline"
            )
            if (
                any(a.status == "unknown" for a in live)
                or (row.checkpoint or {}).get("phase") == "stop_unknown"
            ):
                row.state = "blocked"
            else:
                row.state = "stopping" if live or pending else "stopped"
            if row.state == "stopped":
                row.ended_at = now
        elif row.desired_state == "paused":
            if row.grace_until is None and row.state != "paused":
                row.grace_until = now + row.grace_seconds
            if row.grace_until is not None and now >= row.grace_until:
                for attempt in live:
                    if attempt.status == "running":
                        attempt.cancel_requested = True
            if any(a.status == "unknown" for a in live):
                row.state = "blocked"
            else:
                row.state = (
                    "pausing" if row.prepare_token or any(a.status == "running" for a in live) else "paused"
                )
        elif row.desired_state == "running":
            if row.state != "starting":
                row.state = "blocked" if any(a.status == "unknown" for a in live) else "running"
        if row.state in ("paused", "stopped") and row.state != old:
            row.checkpoint = {"phase": row.state, "at": now, "version": row.version}
            row.grace_until = None
        if row.state != old:
            audit(
                db,
                row.project_id,
                "run.state",
                "runner",
                {"run_id": row.id, "from": old, "state": row.state, "reason": row.reason},
            )
        settle(db, row, now)


def settle(db, row, now):
    for command in db.scalars(
        select(RunCommand).where(RunCommand.run_id == row.id, RunCommand.state.in_(["pending", "unknown"]))
    ):
        target = {
            "preflight": "draft",
            "start": "running",
            "resume": "running",
            "renew": "running",
            "pause": "paused",
            "stop": "stopped",
        }[command.action]
        if (
            command.version != row.version
            or row.state == "failed"
            or (command.action == "preflight" and row.state == "draft" and row.reason)
            or (target != row.desired_state and row.reason)
        ):
            command.state, command.error, command.finished_at = (
                "failed",
                row.reason or "Superseded by another command",
                now,
            )
        elif row.state == target:
            command.state, command.error, command.finished_at = "succeeded", None, now
        elif row.state == "blocked":
            command.state, command.error = (
                "unknown",
                row.reason
                if (row.checkpoint or {}).get("phase") == "stop_unknown"
                else "Attempt state must be reconciled before confirming the run action",
            )
