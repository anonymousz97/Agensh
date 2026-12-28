"""Quarantine commands from another deployment. Restoration never resumes a run."""

import time

from sqlalchemy import or_, select, update

from .domain import Rejected, audit
from .evidence import excerpt
from .gitops import GitError, mirror_path, resolve
from .models import Attempt, Conflict, Control, Delivery, Event, Project, Run, RunCommand, Task

NOTE = "Archived during restore. Reconcile on the operator host"
OUTSTANDING = ("queued", "running", "unknown", "review", "accepting", "staged")


def hold(db, settings, manifest):
    control = db.get(Control, 1, with_for_update=True, populate_existing=True)
    if not control or control.restore_id:
        raise Rejected("Invalid or already held control record")
    control.restore_id = archive = manifest["id"]
    control.paused = True
    control.runner_heartbeat = None
    now = time.time()
    actor = settings.username
    projects = {row.id: row for row in db.scalars(select(Project))}
    if set(projects) != set(manifest["projects"]):
        raise Rejected("The archived project set does not match the Git bundles")
    for pid, project in projects.items():
        # The worker account on the new host requires an explicit new opt-in.
        project.github_config = None
        source = manifest["projects"][pid]
        if project.base_branch != source["base"]:
            raise Rejected("Restored project has a different base branch")
        audit(
            db,
            pid,
            "restore.loaded",
            actor,
            dict(archive=archive, base=project.base_branch, head=source["head"]),
        )
    for run in db.scalars(select(Run).where(or_(Run.state != "stopped", Run.desired_state != "stopped"))):
        audit(
            db,
            run.project_id,
            "restore.run",
            actor,
            dict(archive=archive, run_id=run.id, state=run.state, desired=run.desired_state),
        )
        run.state = run.desired_state = "stopped"
        run.reason = NOTE
        run.ended_at = run.ended_at or now
        run.version += 1
        run.grace_until = run.prepare_token = run.prepare_until = None
    db.execute(
        update(RunCommand)
        .where(RunCommand.state.in_(("pending", "unknown")))
        .values(state="failed", error=NOTE, finished_at=now)
    )
    db.execute(
        update(Conflict)
        .where(Conflict.status.in_(("queued", "running")))
        .values(
            status="stale",
            checked_at=now,
            version=Conflict.version + 1,
            error=NOTE,
            lease_id=None,
            lease_until=None,
        )
    )

    # A rejected PR can still have a close in flight after its attempt ended.
    for ticket in db.scalars(
        select(Delivery).where(Delivery.external.is_not(None), Delivery.state.in_(("review", "rejected")))
    ):
        ticket.lease_id = ticket.lease_until = ticket.next_sync_at = None
        ticket.external = {**ticket.external, "phase": "archived"}

    recorded_tasks = set()
    from .repairs import FINISHED_VERSION_DELTA, retire

    for row in db.scalars(select(Attempt).where(Attempt.status == "question")):
        task = db.get(Task, row.task_id)
        if (
            task
            and task.status == "question"
            and (task.version == (row.request_version or 0) + FINISHED_VERSION_DELTA)
        ):
            message = (task.plan_dialogue or [{}])[-1]
            if (
                row.project_id != task.project_id
                or message.get("attempt_id") != row.id
                or "answer" in message
            ):
                raise Rejected("Archived question has an inconsistent task")
            if message.get("kind") == "repair":
                retire(db, task, row, actor, "restore")
            else:
                from .questions import close

                close(db, row, task, actor, "restore")
    # All open reviews refer to a former host. Keep the exact evidence and
    # original state, but do not re-run a check, publish a branch or send a merge.
    for row in db.scalars(select(Attempt).where(Attempt.status.in_(OUTSTANDING))):
        task = db.get(Task, row.task_id)
        if (
            row.task_id in recorded_tasks
            or not task
            or task.project_id != row.project_id
            or task.accepted_attempt_id
            or task.status == "done"
        ):
            raise Rejected("Outstanding archived attempt has an inconsistent task")
        ticket = db.get(Delivery, row.id)
        detail = dict(
            archive=archive,
            state=row.status,
            generation=row.generation,
            slot=row.slot,
            run_id=row.run_id,
            head_sha=row.head_sha,
            task_id=row.task_id,
        )
        if ticket:
            if (
                ticket.project_id != row.project_id
                or ticket.generation != row.generation
                or ticket.run_id != row.run_id
                or ticket.state == "merged"
            ):
                raise Rejected("Inconsistent archived delivery")
            detail.update(delivery=ticket.state, pull=ticket.pull)
            ticket.state = "blocked"
            ticket.error = NOTE
            ticket.locked_project = ticket.lease_id = ticket.lease_until = None
        audit(db, row.project_id, "restore.held", actor, detail, row.id)
        row.slot = row.lease_until = None
        row.status, row.error = "unknown", NOTE
        task.status, task.updated_at, task.version = "blocked", now, task.version + 1
        task.staged_attempt_id = None
        recorded_tasks.add(row.task_id)
    db.flush()
    if db.scalar(
        select(Delivery.attempt_id)
        .where(or_(Delivery.locked_project.is_not(None), Delivery.state.in_(("queued", "integrating"))))
        .limit(1)
    ):
        raise Rejected("An integration would be replayed. Rejecting the archive")
    return len(recorded_tasks)


def release(db, settings, archive, reason, stopped, reviewed):
    control = db.get(Control, 1, with_for_update=True)
    if not archive or not control or control.restore_id != archive:
        raise Rejected("The supplied archive ID does not match a pending restore")
    if not stopped or not reviewed or len(reason.strip()) < 5:
        raise Rejected(
            "Confirm the old host is stopped and all external effects were reviewed. Provide a reason"
        )
    reason = excerpt(reason, 2000)
    now = time.time()
    count = 0
    projects = list(db.scalars(select(Project)))
    for project in projects:
        evidence = db.scalar(
            select(Event)
            .where(
                Event.project_id == project.id,
                Event.kind == "restore.loaded",
                Event.detail["archive"].as_string() == archive,
            )
            .order_by(Event.created_at.desc(), Event.id.desc())
            .limit(1)
        )
        try:
            actual = resolve(mirror_path(settings, project), "refs/heads/" + project.base_branch)
        except (OSError, GitError):
            raise Rejected("Cannot verify restored project mirror") from None
        if (
            not evidence
            or evidence.detail.get("archive") != archive
            or evidence.detail["head"] != actual
            or evidence.detail["base"] != project.base_branch
        ):
            raise Rejected("Restored project base changed before reconciliation")
    for row in db.scalars(select(Attempt).where(Attempt.status == "unknown")):
        event = db.scalar(
            select(Event)
            .where(
                Event.project_id == row.project_id,
                Event.attempt_id == row.id,
                Event.kind == "restore.held",
                Event.detail["archive"].as_string() == archive,
            )
            .order_by(Event.created_at.desc())
            .limit(1)
        )
        task = db.get(Task, row.task_id)
        if (
            not event
            or event.detail["archive"] != archive
            or not task
            or task.status != "blocked"
            or task.accepted_attempt_id
        ):
            raise Rejected("Missing restore evidence or task changed")
        row.status = "cancelled" if event.detail["state"] == "queued" else "failed"
        row.ended_at = now
        row.error = "Retired after restore. Explicit retry required"
        task.status, task.updated_at, task.version = row.status, now, task.version + 1
        audit(
            db,
            row.project_id,
            "restore.retired",
            settings.username,
            dict(archive=archive, status=row.status, generation=row.generation),
            row.id,
        )
        count += 1
    for project in projects:
        audit(db, project.id, "restore.reconciled", settings.username, dict(archive=archive, reason=reason))
    control.restore_id = None
    control.paused = True
    return count
