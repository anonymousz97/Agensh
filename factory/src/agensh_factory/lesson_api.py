"""Owner-only, explicit promotion and retirement of accepted project observations."""

import time
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import Field, field_validator
from sqlalchemy import case, distinct, func, select
from sqlalchemy.orm import aliased

from . import learning
from .agents import Strict
from .domain import Rejected, audit
from .models import Attempt, Lesson, LessonUse, Project, Task
from .plan_protocol import checked


class Observation(Strict):
    attempt_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    head_sha: str = Field(pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")
    check_index: int = Field(ge=0, lt=20)
    observation: str = Field(min_length=10, max_length=500)

    @field_validator("observation")
    @classmethod
    def safe(cls, value):
        if len(value.strip()) < 10 or not value.isprintable():
            raise ValueError("Describe a concrete observation in one line")
        return checked(value.strip())


class Decision(Strict):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["proposed", "verified"]


def project(db, project_id, lock=True):
    row = db.get(Project, project_id, with_for_update=lock)
    if not row or row.id != project_id:
        raise Rejected("Unknown project")
    return row


def totals(db, project_id, ids):
    """A later accepted task is an outcome, never a causal attribution to an observation."""
    accepted = aliased(Attempt)
    return {
        lesson_id: dict(uses=uses, accepted_tasks=done, failed_attempts=failed)
        for lesson_id, uses, done, failed in db.execute(
            select(
                LessonUse.lesson_id,
                func.count(),
                func.count(distinct(case((accepted.id.is_not(None), Task.id)))),
                func.count(case((Attempt.status.in_(("failed", "rejected")), 1))),
            )
            .select_from(LessonUse)
            .join(Lesson, (Lesson.id == LessonUse.lesson_id) & (Lesson.revision == LessonUse.revision))
            .join(Attempt, Attempt.id == LessonUse.attempt_id)
            .join(Task, Task.id == Attempt.task_id)
            .outerjoin(
                accepted,
                (accepted.id == Task.accepted_attempt_id)
                & (accepted.task_id == Task.id)
                & (accepted.project_id == project_id)
                & (accepted.status == "accepted")
                & (Task.status == "done"),
            )
            .where(
                Attempt.project_id == project_id,
                Lesson.project_id == project_id,
                Task.project_id == project_id,
                Attempt.generation == LessonUse.generation,
                LessonUse.lesson_id.in_(ids),
            )
            .group_by(LessonUse.lesson_id)
        )
    }


def view(db, settings, item, counts=None):
    row = db.get(Attempt, item.attempt_id)
    task = db.get(Task, row.task_id) if row and row.project_id == item.project_id else None
    info = {
        key: getattr(item, key)
        for key in (
            "id",
            "attempt_id",
            "head_sha",
            "check_index",
            "kind",
            "revision",
            "status",
            "observation",
            "created_by",
            "created_at",
            "verified_by",
            "verified_at",
            "retired_by",
            "retired_at",
        )
    }
    return dict(
        **info,
        eligible=item.status != "retired" and learning.eligible(db, settings, item),
        task_title=task.title if task and task.project_id == item.project_id else None,
        run_id=row.run_id if task else None,
        **(counts or dict(uses=0, accepted_tasks=0, failed_attempts=0)),
    )


def event(db, item, user):
    audit(
        db,
        item.project_id,
        "lesson." + item.status,
        user,
        dict(lesson_id=item.id, head_sha=item.head_sha, check_index=item.check_index, revision=item.revision),
        item.attempt_id,
    )


def register_lessons(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}/lessons", tags=["learning"])

    @router.get("")
    def lessons(project_id: str, retired: bool = False, offset: int = Query(0, ge=0), db=DB, user=USER):
        project(db, project_id, lock=False)
        rows = list(
            db.scalars(
                select(Lesson)
                .where(
                    Lesson.project_id == project_id,
                    Lesson.status == "retired" if retired else Lesson.status != "retired",
                )
                .order_by(Lesson.created_at.desc(), Lesson.id.desc())
                .offset(offset)
                .limit(13)
            )
        )
        page = rows[:12]
        usage = totals(db, project_id, [item.id for item in page]) if page else {}
        return dict(
            items=[view(db, settings, item, usage.get(item.id)) for item in page], more=len(rows) > 12
        )

    @router.post("")
    def propose_lesson(project_id: str, payload: Observation, db=DB, user=USER):
        project(db, project_id)
        fields = payload.model_dump()
        pin = learning.proof(db, settings, project_id, **fields)
        item = db.scalar(
            select(Lesson).where(Lesson.project_id == project_id, Lesson.revision == pin["revision"])
        )
        if not item:
            item = Lesson(project_id=project_id, created_by=user, **fields, **pin)
            db.add(item)
            db.flush()
            event(db, item, user)
        return view(db, settings, item, totals(db, project_id, [item.id]).get(item.id))

    @router.get("/{lesson_id}/uses")
    def lesson_uses(project_id: str, lesson_id: str, offset: int = Query(0, ge=0), db=DB, user=USER):
        item = db.get(Lesson, lesson_id)
        if not item or item.project_id != project_id or item.id != lesson_id:
            raise Rejected("Unknown lesson in this project")
        rows = (
            db.execute(
                select(
                    LessonUse.attempt_id,
                    LessonUse.created_at,
                    Attempt.status,
                    Attempt.run_id,
                    Attempt.task_id,
                    Task.title,
                )
                .select_from(LessonUse)
                .join(Attempt, Attempt.id == LessonUse.attempt_id)
                .join(Task, Task.id == Attempt.task_id)
                .where(
                    LessonUse.lesson_id == item.id,
                    LessonUse.revision == item.revision,
                    Attempt.project_id == project_id,
                    Task.project_id == project_id,
                    Attempt.generation == LessonUse.generation,
                )
                .order_by(LessonUse.created_at.desc(), LessonUse.attempt_id.desc())
                .offset(offset)
                .limit(13)
            )
            .mappings()
            .all()
        )
        return dict(items=[dict(row) for row in rows[:12]], more=len(rows) > 12)

    @router.post("/{lesson_id}/{action}")
    def resolve_lesson(
        project_id: str,
        lesson_id: str,
        action: Literal["verify", "retire"],
        payload: Decision,
        db=DB,
        user=USER,
    ):
        project(db, project_id)
        item = db.get(Lesson, lesson_id, with_for_update=True)
        if (
            not item
            or item.id != lesson_id
            or item.project_id != project_id
            or item.revision != payload.revision
        ):
            raise Rejected("Unknown or stale lesson in this project")
        verify = action == "verify"
        target = "verified" if verify else "retired"
        actor = item.verified_by if verify else item.retired_by
        if item.status != target or actor != user:
            if item.status != payload.status or (verify and item.status != "proposed"):
                raise Rejected("Lesson status changed. Refresh before deciding")
            if verify:
                if not learning.eligible(db, settings, item):
                    raise Rejected("Source evidence no longer matches this lesson")
                item.verified_by, item.verified_at = user, time.time()
            else:
                item.retired_by, item.retired_at = user, time.time()
            item.status = target
            event(db, item, user)
        return view(db, settings, item, totals(db, project_id, [item.id]).get(item.id))

    app.include_router(router)
