"""Restart an interrupted handoff only before a receiver could have done any work."""

from sqlalchemy import select

from . import leases, repairs
from .agents import requested_runtime
from .assignment import identity, validate
from .domain import Rejected, audit, enqueue
from .models import Artifact, Attempt, Control, Delivery, Event, Run, SessionTrace, Task, Usage

MAX_HANDOFFS = 2


def untouched(db, settings, row):
    if (
        row.status != "running"
        or row.cancel_requested
        or row.received_at is not None
        or row.started_at is None
        or row.ended_at is not None
        or not row.lease_until
        or row.error
        or row.waiting
        or row.checks
        or row.review
        or row.native_session
        or row.workspace
        or row.checkout
        or row.branch
        or row.head_sha
        or row.source_sha
        or row.sync_key
        or row.telemetry_offset
        or row.telemetry_identity
        or row.telemetry_error
    ):
        return False
    fields = identity(row)
    try:
        validate(fields)
    except ValueError:
        return False
    # Even an empty directory means the receiver crossed the handoff boundary.
    # lstat also sees dangling symlinks. A read failure is not proof of absence.
    parent = settings.data / "attempts"
    try:
        if parent.resolve() != parent:
            return False
        (parent / row.id).lstat()
    except FileNotFoundError:
        pass
    except (RuntimeError, OSError):
        return False
    else:
        return False
    events = db.scalars(select(Event).where(Event.attempt_id == row.id)).all()
    queued = [e for e in events if e.kind == "attempt.queued"]
    begins = [e for e in events if e.kind == "session.begin"]
    if (
        len(queued) != 1
        or len(begins) != 1
        or begins[0].actor != "runner"
        or queued[0].actor != row.requested_by
        or queued[0].detail.get("version") != row.request_version
        or queued[0].detail.get("runtime") != row.runtime
        or any(e.project_id != row.project_id for e in events)
        or any(
            e.kind in ("session.end", "attempt.received", "attempt.granted", "attempt.unknown")
            or e.created_at >= begins[0].created_at
            and e.id != begins[0].id
            and e.kind not in ("attempt.resumed", "attempt.queued")
            for e in events
        )
    ):
        return False
    for key in ("task_id", "run_id", "command_id", "generation", "slot", "request_version"):
        if begins[0].detail.get(key) != fields[key]:
            return False
    if db.get(Delivery, row.id) or db.get(SessionTrace, row.id):
        return False
    return not any(
        db.scalar(select(model.id).where(model.attempt_id == row.id).limit(1)) for model in (Artifact, Usage)
    )


def requeue(runner, db, row, reason):
    """Caller owns the runner lock, has no live receiver and holds project locks."""
    if (
        not row.run_id
        or row.runtime not in (*repairs.AGENTS, "checks")
        or row.id in runner.generations
        or db.get(Control, 1).paused
    ):
        return False
    run = db.get(Run, row.run_id, with_for_update=True)
    if (
        not run
        or not run.auto_recover
        or run.delivery != "local"
        or run.project_id != row.project_id
        or run.desired_state != "running"
        or run.state != "running"
        or not repairs.run_open(run)
    ):
        return False
    count = (row.recovery or {}).get("round", 0)
    if type(count) is not int or not 0 <= count < MAX_HANDOFFS or not untouched(db, runner.settings, row):
        return False
    task = db.get(Task, row.task_id, with_for_update=True)
    # The planner's one formatting retry is part of the assignment. A lost
    # handoff must preserve both its correction prompt and its retry limit.
    key = ("format:recover:" if row.idempotency_key.startswith("format:") else "recover:") + row.id
    if (
        not task
        or not leases.valid_task(task, row)
        or not repairs.can_assign(db, runner.settings, row.project_id, row.requested_by)
        or db.scalar(
            select(Attempt.id)
            .where(
                Attempt.task_id == row.task_id,
                Attempt.id != row.id,
                (Attempt.status.in_(("queued", "running", "unknown", "accepting", "review")))
                | (Attempt.idempotency_key == key),
            )
            .limit(1)
        )
    ):
        return False
    if row.runtime in repairs.AGENTS and (
        not row.agent_profile or not row.agent_role or repairs.model_block(db, row, run)
    ):
        return False
    try:
        with db.begin_nested():
            row.error = "Worker lost before handoff. Requeued under a new command."
            runner.finish(db, row, "failed")
            db.flush()
            child = enqueue(
                db,
                row.project_id,
                row.task_id,
                task.version,
                requested_runtime(row),
                key,
                row.requested_by,
                run.id,
                from_plan=bool(task.plan_id),
                repair=row.repair,
                flow=row.flow,
                independent_qa=row.independent_qa,
                pinned_agent=(row.agent_role, row.agent_profile) if row.agent_profile else None,
            )
            if (child.runtime, child.independent_qa, child.flow) != (
                row.runtime,
                row.independent_qa,
                row.flow,
            ):
                raise Rejected("Cannot restore the original assignment")
            child.base_sha = row.base_sha
            child.recovery = {
                "origin_id": (row.recovery or {}).get("origin_id", row.id),
                "previous_id": row.id,
                "round": count + 1,
                "reason": reason,
            }
            if (row.flow or {}).get("kind") == "checkpoint":
                from .checkpoints import author

                source = author(db, row)
                source.worker_checkpoint = {**source.worker_checkpoint, "next_id": child.id}
            audit(
                db,
                row.project_id,
                "attempt.requeued",
                "runner",
                {**child.recovery, "next_id": child.id},
                row.id,
            )
    except Rejected:
        return False
    return True
