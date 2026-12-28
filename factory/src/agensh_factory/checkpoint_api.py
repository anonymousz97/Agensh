"""Project-scoped, explicit handoff from a completed author to a new checks lease."""

from pydantic import Field
from sqlalchemy import select

from . import checkpoints, repairs
from .agents import Strict
from .budget import Budgets, allocation
from .domain import Rejected, audit, enqueue, get_project, get_task
from .leases import retry_version
from .models import Attempt, Event, Project, Run, present
from .plan_recheck import Revision
from .runs import scoped_run


class Resume(Strict):
    version: int = Field(ge=1)
    run_id: str | None = Field(pattern=r"^[0-9a-f]{32}$")
    generation: str = Field(pattern=r"^[0-9a-f]{32}$")
    base_sha: Revision
    head_sha: Revision
    idempotency_key: str = Field(min_length=8, max_length=60)


def eligible(db, settings, source, user, *, lock=False):
    project = get_project(db, source.project_id)
    task = get_task(db, source.project_id, source.task_id)
    run = scoped_run(db, source.project_id, source.run_id, lock=lock) if source.run_id else None
    data = source.worker_checkpoint
    if (
        not data
        or data.get("next_id")
        or not source.request_version
        or retry_version(db, source) != task.version
        or task.status != source.status
        or task.accepted_attempt_id
        or task.staged_attempt_id
        or not repairs.run_open(run)
    ):
        raise Rejected("Only the latest interrupted work on an active run can resume")
    expected = source.request_version + repairs.FINISHED_VERSION_DELTA
    recovered = db.scalar(
        select(Event).where(
            Event.project_id == project.id, Event.attempt_id == source.id, Event.kind == "attempt.recovered"
        )
    )
    if recovered:
        if (
            recovered.detail.get("generation") != source.generation
            or recovered.detail.get("slot") != data.get("slot")
            or recovered.detail.get("run_id") != source.run_id
        ):
            raise Rejected("The recovery receipt no longer matches this assignment")
        expected += 1
    if task.version != expected:
        raise Rejected("Task changed since the checkpoint")
    if run and run.delivery == "github" and source.requested_by != user:
        raise Rejected("The original operator must resume a GitHub assignment")
    Budgets(db).ensure_open(allocation(db, project.id), run, "checks")
    checkpoints.verify_source(db, settings, project, task, run, source)
    return task.version


def checkpoint_view(db, settings, source, user):
    data = source.worker_checkpoint
    if not data:
        if (
            source.runtime in repairs.AGENTS
            and source.received_at
            and source.status in ("unknown", "failed", "cancelled")
            and not source.checks
            and not source.repair
            and (source.flow or {}).get("kind") in (None, "stage")
        ):
            run = db.get(Run, source.run_id) if source.run_id else None
            reason = "no_confirmed_commit"
            if run and run.delivery not in ("local", "github"):
                reason = "unsupported_delivery"
            elif (source.agent_profile or {}).get("permissions") == "read-only":
                reason = "read_only"
            return dict(state="unavailable", can_resume=False, reason=reason)
        return None
    try:
        view = checkpoints.recorded(db, source)
        view["completed"] = [
            {"index": item["index"], "exit_code": item["exit_code"]} for item in data["completed"]
        ]
        view["inputs"] = checkpoints.inputs(source)
    except (Rejected, KeyError, TypeError):
        return dict(state="unavailable", can_resume=False, reason="incomplete_record")
    view.update(state=source.status, can_resume=False, next_id=data.get("next_id"))
    if view["next_id"]:
        view.update(state="resumed")
    elif source.status in ("failed", "cancelled"):
        if source.checks:
            view.update(state="finished")
        elif db.info.get("role") not in ("operator", "owner"):
            view.update(state="restricted")
        else:
            try:
                version = eligible(db, settings, source, user)
            except Rejected as exc:
                view.update(state="blocked", reason=str(exc))
            else:
                view.update(state="ready", version=version, can_resume=True)
    return view


def register_checkpoints(app, DB, USER, settings):
    @app.post("/api/projects/{project_id}/attempts/{attempt_id}/resume-checkpoint", status_code=202)
    def resume_checkpoint(project_id: str, attempt_id: str, payload: Resume, db=DB, user=USER):
        db.get(Project, project_id, with_for_update=True)
        source = db.get(Attempt, attempt_id, with_for_update=True)
        if not source or source.project_id != project_id or source.id != attempt_id:
            raise Rejected("Attempt not found in this project")
        checkpoints.recorded(db, source)
        data = source.worker_checkpoint
        if (
            source.run_id != payload.run_id
            or data.get("generation") != payload.generation
            or data.get("base_sha") != payload.base_sha
            or data.get("head_sha") != payload.head_sha
        ):
            raise Rejected("Checkpoint identity changed. Refresh the attempt")
        key = "resume:" + source.id + ":" + payload.idempotency_key
        previous = db.scalar(
            select(Attempt).where(
                Attempt.task_id == source.task_id,
                Attempt.idempotency_key == key,
            )
        )
        if previous:
            if (
                previous.id != data.get("first_id")
                or previous.requested_by != user
                or previous.project_id != project_id
                or previous.run_id != source.run_id
                or previous.request_version != payload.version
                or previous.idempotency_key != key
                or previous.flow != checkpoints.link(source)
            ):
                raise Rejected("Another command already owns this key")
            return present(db, previous)
        if eligible(db, settings, source, user, lock=True) != payload.version:
            raise Rejected("Task changed since the checkpoint")
        child = enqueue(
            db,
            project_id,
            source.task_id,
            payload.version,
            "checks",
            key,
            user,
            source.run_id,
            flow=checkpoints.link(source),
            independent_qa=source.independent_qa,
        )
        child.base_sha = payload.base_sha
        source.worker_checkpoint = {**data, "first_id": child.id, "next_id": child.id}
        audit(
            db,
            project_id,
            "checkpoint.resumed",
            user,
            dict(task_id=source.task_id, run_id=source.run_id, version=payload.version, **child.flow),
            child.id,
        )
        return present(db, child)
