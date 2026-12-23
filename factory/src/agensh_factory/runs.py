"""Durable run commands and observed state; requested actions are never optimistic success."""

import shutil
import subprocess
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


def preflight(settings, runtime):
    result = {"runtime": runtime, "transport": "local", "ok": True}
    if runtime != "checks":
        binary = shutil.which(settings.codex_binary)
        if not binary:
            raise Rejected("Codex executable not found on the runner host")
        version = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=10, check=True
        )
        result["harness_version"] = version.stdout.strip()[:120]
    if runtime == "agensh":
        for path in ("skills/infra/acp.py", "core/agent/codex/acp.py", "core/agent/acp_events.py"):
            if not (settings.agensh_root / path).is_file():
                raise Rejected("Agensh source not found; configure FACTORY_AGENSH_ROOT")
        result["transport"] = "agensh-acp-stdio"
    return result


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

    db.execute(select(Project).where(Project.id == project_id).with_for_update()).scalar_one()
    row = scoped_run(db, project_id, run_id, lock=True)
    previous = db.scalar(
        select(RunCommand).where(RunCommand.run_id == run_id, RunCommand.idempotency_key == key)
    )
    if previous:
        if previous.action != action:
            raise Rejected("Idempotency key already belongs to another action")
        return previous
    allowed = {
        "start": {"draft"},
        "pause": {"running", "starting"},
        "resume": {"paused"},
        "stop": {"draft", "starting", "running", "pausing", "paused", "blocked"},
    }
    if row.version != version or row.state not in allowed[action]:
        raise Rejected("Run state/revision changed; refresh before controlling it")
    now = time.time()
    if action in ("start", "resume"):
        if row.started_at and now >= row.started_at + row.duration:
            raise Rejected("Run deadline elapsed; create a new run")
        Budgets(db).ensure_open(allocation(db, project_id), row, row.runtime)
    desired, observed = {
        "start": ("running", "starting"),
        "resume": ("running", "starting"),
        "pause": ("paused", "pausing"),
        "stop": ("stopped", "stopping"),
    }[action]
    updated = db.execute(
        update(Run)
        .where(Run.id == row.id, Run.version == version)
        .values(version=version + 1, desired_state=desired, state=observed, reason=None)
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        raise Rejected("Concurrent run command; refresh")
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
            continue
        live = list(
            db.scalars(
                select(Attempt).where(
                    Attempt.run_id == row.id, Attempt.status.in_(["queued", "running", "unknown"])
                )
            )
        )
        if row.desired_state != "stopped":
            if row.started_at and now >= row.started_at + row.duration:
                row.desired_state, row.reason = "stopped", "deadline"
            elif row.desired_state == "running" or any(a.status == "running" for a in live):
                decision = budgets.decision(allocation(db, row.project_id), row)
                if decision:
                    row.desired_state, row.reason = decision
        if row.desired_state == "stopped":
            for attempt in live:
                if row.reason and row.reason.endswith("tokens"):
                    request_stop(db, attempt, row.reason)
                else:
                    attempt.cancel_requested = True
            row.state = (
                "blocked" if any(a.status == "unknown" for a in live) else "stopping" if live else "stopped"
            )
            if row.state == "stopped":
                row.ended_at = now
        elif row.desired_state == "paused":
            row.state = "pausing" if any(a.status in ("running", "unknown") for a in live) else "paused"
        elif row.desired_state == "running":
            if row.preflight is None:
                try:
                    row.preflight = preflight(settings, row.runtime)
                except (Rejected, OSError, subprocess.SubprocessError) as error:
                    row.state, row.reason = "failed", str(error)[:2000]
            if row.state != "failed":
                row.state = "blocked" if any(a.status == "unknown" for a in live) else "running"
                if row.started_at is None:
                    row.started_at = now
        if row.state != old:
            audit(
                db,
                row.project_id,
                "run.state",
                "runner",
                {"run_id": row.id, "from": old, "state": row.state, "reason": row.reason},
            )
        for command in db.scalars(
            select(RunCommand).where(
                RunCommand.run_id == row.id, RunCommand.state.in_(["pending", "unknown"])
            )
        ):
            target = {"start": "running", "resume": "running", "pause": "paused", "stop": "stopped"}[
                command.action
            ]
            if (
                command.version != row.version
                or row.state == "failed"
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
                    "Attempt state must be reconciled before confirming the run action",
                )
