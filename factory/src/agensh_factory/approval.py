"""An owner may request one merge. Integration rechecks authority and revision at execution."""

import time

from sqlalchemy import select, update

from .delivery import gates, matches
from .domain import Rejected, audit
from .models import Attempt, Delivery, Membership, Project, Run, Task, identifier, present


def owner(db, settings, project_id, user):
    if user == settings.username:
        return True
    membership = db.get(Membership, (project_id, user), populate_existing=True)
    return bool(membership and membership.username == user and membership.role == "owner")


def independent(db, row, user):
    if not row.requested_by or row.requested_by == user:
        return False
    if not row.independent_qa:
        return True
    # A responder can differ from the person who commissioned the change.
    # Neither may self-approve this step or an earlier step included in its PR.
    from .staging import integrated

    task, run = db.get(Task, row.task_id), db.get(Run, row.run_id)
    if not task or not run or not (row.flow or {}).get("source_id"):
        return False
    targets = [row]
    if integrated(run, task):
        targets.extend(
            db.scalars(
                select(Attempt)
                .join(Task, Task.staged_attempt_id == Attempt.id)
                .where(
                    Task.project_id == row.project_id, Task.plan_id == task.plan_id, Task.status == "staged"
                )
            )
        )
    for candidate in targets:
        source_id = (candidate.flow or {}).get("source_id")
        author = db.get(Attempt, source_id) if source_id else None
        if (
            not author
            or not author.requested_by
            or not candidate.requested_by
            or user in (candidate.requested_by, author.requested_by)
        ):
            return False
    return True


def view(db, row, user):
    data = db.get(Delivery, row.id)
    if data is None or data.project_id != row.project_id:
        return None
    privileged = db.info.get("role") == "owner"
    checks = [
        {"head_sha": c.get("head_sha"), "exit_code": c.get("exit_code"), "source": c.get("source")}
        for c in data.base_checks
    ]
    return dict(
        state=data.state,
        head_sha=data.head_sha,
        base_sha=data.base_sha,
        issue=data.issue,
        pull=data.pull,
        protected_paths=data.protected_paths,
        base_checks=checks,
        error=data.error if privileged else ("Integration blocked" if data.error else None),
        can_approve=privileged
        and row.status == data.state == "review"
        and independent(db, row, user)
        and db.get(Run, row.run_id).state in ("running", "paused"),
        decision=data.decision if privileged else None,
        receipt=data.receipt,
        updated_at=data.updated_at,
    )


def validate(db, settings, row, data, run, task, actor, confirmed):
    if (
        not matches(data, row, run)
        or not data.pull
        or not data.issue
        or row.cancel_requested
        or not task
        or task.status != "review"
        or task.project_id != row.project_id
        or row.request_version is None
        or task.version != row.request_version + 3
        or run.state not in ("running", "paused")
        or run.desired_state == "stopped"
    ):
        raise Rejected("Assignment, task, revision or run changed before integration")
    if not independent(db, row, actor) or not owner(db, settings, row.project_id, actor):
        raise Rejected("Independent project owner authority required")
    if data.protected_paths and not confirmed:
        raise Rejected("Acknowledge protected path changes before approving")
    if any(v != "success" for v in gates(settings, data, run, row.checks).values()):
        raise Rejected("All declared checks must pass on the current base and head")
    from .staging import review

    review(db, settings, db.get(Project, row.project_id), run, task, row)


def request(db, settings, row, payload, actor):
    data = db.get(Delivery, row.id, with_for_update=True)
    if not data or row.head_sha != payload.head_sha:
        raise Rejected("No Gitea delivery for this revision")
    previous = data.decision or {}
    if (
        row.status == "accepting"
        and previous.get("actor") == actor
        and previous.get("reason") == payload.reason
        and previous.get("head_sha") == payload.head_sha
        and previous.get("confirm_protected") == payload.confirm_protected
    ):
        return present(db, row)
    if row.status != "review" or data.state != "review":
        raise Rejected("Delivery is already claimed or not reviewable")
    run = db.get(Run, row.run_id)
    task = db.get(Task, row.task_id)
    validate(db, settings, row, data, run, task, actor, payload.confirm_protected)
    changed = db.execute(
        update(Attempt)
        .where(
            Attempt.id == row.id,
            Attempt.status == "review",
            Attempt.head_sha == payload.head_sha,
            Attempt.cancel_requested.is_(False),
        )
        .values(status="accepting")
    )
    if changed.rowcount != 1:
        raise Rejected("Another reviewer already claimed this revision")
    data.state, data.error = "queued", None
    data.decision = dict(
        id=identifier(),
        actor=actor,
        reason=payload.reason,
        at=time.time(),
        policy="gitea-ff-v1",
        base_sha=data.base_sha,
        head_sha=data.head_sha,
        generation=data.generation,
        task_version=task.version,
        confirm_protected=payload.confirm_protected,
    )
    audit(db, row.project_id, "delivery.queued", actor, data.decision, row.id)
    db.flush()
    return present(db, row)


def ensure_unlocked(db, project_id):
    if db.scalar(select(Delivery.attempt_id).where(Delivery.locked_project == project_id).limit(1)):
        raise Rejected("Another integration owns the project. Wait for its receipt")


def withdraw(db, row, payload, user):
    current = db.get(Delivery, row.id, with_for_update=True)
    if (
        row.status != "accepting"
        or not current
        or current.project_id != row.project_id
        or current.state != "unknown"
        or row.head_sha != payload.head_sha
        or not current.receipt
        or current.receipt.get("phase") != "requested"
        or current.receipt.get("head_sha") != row.head_sha
    ):
        raise Rejected("Only an unconfirmed merge of the selected revision can be withdrawn")
    decision = {"actor": user, "at": time.time(), "reason": payload.reason, "head_sha": row.head_sha}
    current.receipt = {**current.receipt, "withdrawal": decision}
    current.lease_until = 0
    audit(db, row.project_id, "integration.withdraw_requested", user, decision, row.id)
    return {"state": "pending"}
