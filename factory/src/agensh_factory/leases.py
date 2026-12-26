"""A receiver can act only on its leased slot, task revision and generation."""

import time

from sqlalchemy import select

from .domain import audit
from .models import Attempt, Event, Run, Task, identifier

# Leave room for a bounded clone/fetch plus scheduling delay. Running subprocesses
# renew while being supervised. Expiry never silently recycles a worker slot.
LEASE_SECONDS = 180


class Fenced(Exception):
    pass


def retry_version(db, row):
    if (
        db.info.get("role") not in ("owner", "operator")
        or row.runtime == "sync"
        or row.status not in ("failed", "cancelled", "rejected", "tested")
    ):
        return None
    task = db.get(Task, row.task_id)
    if not task or task.project_id != row.project_id or task.status not in ("failed", "cancelled"):
        return None
    if row.run_id:
        run = db.get(Run, row.run_id)
        if not run or run.state != "running" or run.desired_state != "running":
            return None
    latest = db.scalar(
        select(Attempt.id)
        .where(Attempt.task_id == task.id)
        .order_by(Attempt.created_at.desc(), Attempt.id.desc())
        .limit(1)
    )
    return task.version if latest == row.id else None


def command_status(db, row):
    """The attempt doubles as a dispatch outbox. Success here is not task acceptance."""
    state = {
        "queued": "pending",
        "running": "running" if row.received_at else "accepted",
        "planned": "succeeded",
        "tested": "succeeded",
        "staged": "succeeded",
        "question": "succeeded",
        "review": "succeeded",
        "accepting": "succeeded",
        "accepted": "succeeded",
        "rejected": "succeeded",
        "failed": "failed",
        "cancelled": "cancelled",
    }.get(row.status, "unknown")
    slot = row.slot
    if slot is None and row.generation:
        begin = db.scalar(
            select(Event)
            .where(
                Event.project_id == row.project_id, Event.attempt_id == row.id, Event.kind == "session.begin"
            )
            .order_by(Event.created_at.desc())
            .limit(1)
        )
        if begin and begin.detail.get("generation") == row.generation:
            slot = begin.detail.get("slot")
    return dict(
        id=row.id,
        state=state,
        actor=row.requested_by,
        task_id=row.task_id,
        version=row.request_version,
        retry_version=retry_version(db, row),
        run_id=row.run_id,
        slot=slot,
        generation=row.generation,
        lease_until=row.lease_until,
        cancel_requested=row.cancel_requested,
        requested_at=row.created_at,
        received_at=row.received_at,
        ended_at=row.ended_at,
        observed_at=time.time(),
    )


def free_slot(db, capacity):
    occupied = set(db.scalars(select(Attempt.slot).where(Attempt.slot.is_not(None))))
    return next((slot for slot in range(1, capacity + 1) if slot not in occupied), None)


def valid_task(task, row):
    return (
        task.project_id == row.project_id
        and task.status == "running"
        and row.request_version is not None
        and task.version == row.request_version + 2
    )


def claim(db, row, slot):
    task = db.get(Task, row.task_id, with_for_update=True)
    if row.request_version is None and task.status == "assigned":  # existing queue on upgrade
        row.request_version = task.version - 1
    if (
        task.project_id != row.project_id
        or task.status != "assigned"
        or row.request_version != task.version - 1
    ):
        row.status, row.error, row.ended_at = "failed", "Queued task revision changed", time.time()
        audit(db, row.project_id, "attempt.stale", "runner", {"reason": row.error}, row.id)
        return False
    now = time.time()
    row.status, row.generation, row.slot = "running", identifier(), slot
    row.started_at = row.heartbeat_at = now
    row.lease_until = now + LEASE_SECONDS
    task.status, task.version, task.updated_at = "running", task.version + 1, now
    audit(
        db,
        row.project_id,
        "session.begin",
        "runner",
        {
            "generation": row.generation,
            "request_version": row.request_version,
            "slot": slot,
            "reservation_tokens": row.reservation_tokens,
            "run_id": row.run_id,
            "task_id": task.id,
            "command_id": row.id,
        },
        row.id,
    )
    return True


def renew(db, row, generation):
    now = time.time()
    if (
        row.status != "running"
        or row.generation != generation
        or not generation
        or row.slot is None
        or not row.lease_until
        or now >= row.lease_until
        or not valid_task(db.get(Task, row.task_id), row)
    ):
        raise Fenced("Assignment version, generation or lease changed")
    row.heartbeat_at = now
    row.lease_until = now + LEASE_SECONDS


def fence(db, row, reason, phase=None):
    task = db.get(Task, row.task_id, with_for_update=True)
    if (
        valid_task(task, row)
        or (row.request_version is None and task.status in ("assigned", "running"))
        or (task.status == "assigned" and row.request_version == task.version - 1)
    ):
        task.status, task.version, task.updated_at = "blocked", task.version + 1, time.time()
    row.status, row.error = "unknown", reason
    audit(
        db,
        row.project_id,
        "attempt.unknown",
        "runner",
        {
            "reason": reason,
            "phase": phase,
            "generation": row.generation,
            "slot": row.slot,
            "run_id": row.run_id,
        },
        row.id,
    )
