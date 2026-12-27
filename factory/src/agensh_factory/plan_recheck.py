"""Refresh a stale parallel delivery in a private clone. Never accept the resulting commit."""

import time
from typing import Annotated

from pydantic import Field
from sqlalchemy import select

from .agents import Strict
from .domain import Rejected, audit, enqueue, get_project, get_task
from .gitops import conflict_check, git, mirror_path, resolve
from .models import Attempt, Conflict
from .runs import scoped_run

Revision = Annotated[str, Field(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")]


class Refresh(Strict):
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    base_sha: Revision
    head_sha: Revision
    verify: bool = Field(default=False, strict=True)


def current(settings, project):
    return resolve(mirror_path(settings, project), project.base_branch)


def request(db, settings, plan, payload, user):
    from . import staging

    run = scoped_run(db, plan.project_id, plan.run_id, lock=True)
    if run.workflow in staging.COMBINED:
        raise Rejected("An integrated plan must be analyzed on its current base")
    if (run.workflow != "manual") != payload.verify:
        raise Rejected("Confirm the independent tester for the updated base")
    previous = db.get(Attempt, payload.attempt_id)
    if (
        not previous
        or previous.project_id != plan.project_id
        or previous.run_id != plan.run_id
        or previous.head_sha != payload.head_sha
    ):
        raise Rejected("The previous revision is not part of this run")
    task = get_task(db, plan.project_id, previous.task_id)
    if task.plan_id != plan.id or not task.plan_step:
        raise Rejected("Expected an approved plan task")
    key = "plan-recheck:" + previous.id
    prior = db.scalar(select(Attempt).where(Attempt.task_id == task.id, Attempt.idempotency_key == key))
    if prior:
        if (prior.source_sha, prior.base_sha, prior.requested_by) != (
            payload.head_sha,
            payload.base_sha,
            user,
        ):
            raise Rejected("The previous recheck used a different request")
        return prior
    project = get_project(db, plan.project_id)
    if (
        run.delivery != "local"
        or project.require_pr
        or previous.status != "review"
        or task.status != "review"
    ):
        raise Rejected("Select a local delivery awaiting review")
    base = current(settings, project)
    if (
        base != payload.base_sha
        or base in (previous.base_sha, previous.head_sha)
        or resolve(mirror_path(settings, project), previous.branch) != previous.head_sha
    ):
        raise Rejected("Refresh the plan. Only a stale delivery at the recorded revision may be rechecked")
    if payload.verify:
        if previous.independent_qa:
            staging.verified(db, settings, mirror_path(settings, project), project, task, run, previous)
        elif run.workflow != "adaptive" or not staging.low_risk(settings, project, task, previous):
            raise Rejected("The original work does not have the required independent verification")
    previous.status = "rejected"
    previous.review = dict(
        actor=user,
        reason="Replaced by checks on the updated base",
        head_sha=previous.head_sha,
        at=time.time(),
    )
    task.status = "ready"
    task.version += 1
    db.flush()
    new = enqueue(db, project.id, task.id, task.version, "checks", key, user, run.id, from_plan=True)
    new.base_sha, new.source_sha = base, previous.head_sha
    new.independent_qa = payload.verify
    audit(
        db,
        project.id,
        "plan.recheck",
        user,
        dict(
            run_id=run.id,
            task_id=task.id,
            previous_id=previous.id,
            verify=payload.verify,
            head_sha=previous.head_sha,
            base_sha=base,
        ),
        new.id,
    )
    return new


def apply(project, row, directory, base):
    if base != row.base_sha:
        raise Rejected("Mirror changed while this recheck was queued")
    result = conflict_check(directory, base, row.source_sha)
    if not result.pop("merge_clean"):
        return Conflict(
            project_id=project.id,
            base_ref=project.base_branch,
            head_ref="factory/" + row.idempotency_key.removeprefix("plan-recheck:"),
            owner=row.requested_by,
            requested_by=row.requested_by,
            **result,
        )
    git(directory, "merge", "--no-edit", "--no-gpg-sign", "--no-verify", row.source_sha, timeout=90)
    return None
