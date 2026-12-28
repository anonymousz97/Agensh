"""Bounded session history for one assignment. Does not expose raw ACP messages."""

import time

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from . import checkpoints, continuations, verification
from .agents import requested_runtime
from .capacity import fresh, session_observed
from .domain import Rejected, audit, enqueue
from .leases import retry_version
from .models import Attempt, Event, Project, SessionTrace, SessionTurn, present, serialize
from .runs import scoped_run


def report(db, row):
    feed = db.get(SessionTrace, row.id)
    if feed and feed.generation != row.generation:
        feed = None
    condition = (
        Event.attempt_id == row.id,
        Event.project_id == row.project_id,
        Event.kind.like(row.runtime + ".%" if row.runtime in ("codex", "antigravity") else "acp.%"),
    )
    total = db.scalar(select(func.count()).select_from(Event).where(*condition))
    partial = bool(row.telemetry_error or not feed)
    state = "unknown"
    turns = []
    count = None
    if feed:
        if feed.closed_at:
            state = "stopped"
        elif row.status == "running" and fresh(row.heartbeat_at, time.time()) and session_observed(row, feed):
            state = "running" if feed.active_turn is not None else "idle"
        elif row.status not in ("unknown", "queued", "running") and row.ended_at:
            state = "stopped"
            partial = True
        filters = SessionTurn.attempt_id == row.id
        count = db.scalar(select(func.count()).select_from(SessionTurn).where(filters))
        turns = [
            serialize(turn)
            for turn in db.scalars(
                select(SessionTurn).where(filters).order_by(SessionTurn.number.desc()).limit(50)
            )
        ]
    timeline = []
    allowed = ("seq", "turn", "kind", "status", "stop", "reason")
    for item in db.scalars(
        select(Event).where(*condition).order_by(Event.created_at.desc(), Event.id.desc()).limit(100)
    ):
        values = {key: item.detail[key] for key in allowed if key in item.detail}
        timeline.append(dict(id=item.id, at=item.created_at, event=item.kind, **values))
    timeline.sort(key=lambda item: (item["at"], item.get("seq", 0)), reverse=True)
    return dict(
        attempt_id=row.id,
        run_id=row.run_id,
        generation=row.generation,
        native_session=row.native_session,
        coverage="unknown" if not total else "partial" if partial else "observed",
        state=state,
        activity_at=feed.activity_at if feed else None,
        last_event_at=feed.last_event_at if feed else None,
        stop_reason=feed.stop_reason if feed else None,
        event_count=total or None,
        events=timeline,
        turn_count=count if count or (total and not partial) else None,
        turns=turns,
    )


class Retry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=60)
    use_agent: bool = Field(default=False, strict=True)
    fresh: bool = Field(default=False, strict=True)


def register_sessions(app, DB, USER, settings):
    @app.post("/api/projects/{project_id}/attempts/{attempt_id}/retry", status_code=202)
    def retry_attempt(project_id: str, attempt_id: str, payload: Retry, db=DB, user=USER):
        db.scalar(select(Project).where(Project.id == project_id).with_for_update())
        row = db.get(Attempt, attempt_id)
        if not row or row.project_id != project_id:
            raise Rejected("Unknown attempt")
        key = f"retry:{row.id}:{payload.idempotency_key}"
        previous = db.scalar(
            select(Attempt).where(Attempt.task_id == row.task_id, Attempt.idempotency_key == key)
        )
        if not previous and retry_version(db, row) != payload.version:
            raise Rejected("Retry requires the latest failed or cancelled work on an active run")
        rework = row.runtime == "checks" and (
            bool(row.source_sha)
            or checkpoints.resumed(row)
            and (payload.fresh or not verification.pending_tester_commit(row))
        )
        if rework != payload.use_agent:
            raise Rejected("Retrying failed revision checks requires an explicit new agent assignment")
        if rework and checkpoints.resumed(row):
            runtime = requested_runtime(checkpoints.author(db, row))
        else:
            runtime = scoped_run(db, project_id, row.run_id).runtime if rework else requested_runtime(row)
        stage = None
        if not payload.fresh:
            options = verification.retry_options(db, row, payload.version)
            stage = "revision" if continuations.can_revise(row) else options["retry_stage"]
            if stage is None and options["retry_requires_fresh"]:
                raise Rejected("Task revision changed. A fresh assignment is required")
        if previous:
            prior = "repair" if previous.repair else (previous.flow or {}).get("kind")
            if (
                (None if prior == "stage" else prior) != stage
                or previous.requested_by != user
                or previous.request_version != payload.version
            ):
                raise Rejected("This retry key was already used with a different actor or starting revision")
            return present(db, previous)
        if stage == "qa":
            created = verification.review(db, settings, row, user, key)
        elif stage in ("repair", "qa_fix") and verification.interrupted_fix(row):
            created = verification.resume_fix(db, settings, row, user, key)
        elif stage == "qa_fix":
            created = verification.fix(db, settings, row, user, key=key)
        elif stage == "revision":
            created = continuations.revision(db, settings, row, user, payload.version, key)
        else:
            created = enqueue(
                db,
                project_id,
                row.task_id,
                payload.version,
                runtime,
                key,
                user,
                row.run_id,
                independent_qa=row.independent_qa,
            )
        audit(
            db,
            project_id,
            "attempt.retried",
            user,
            {"previous_id": row.id, "task_id": row.task_id, "run_id": row.run_id},
            created.id,
        )
        return present(db, created)

    @app.get("/api/projects/{project_id}/attempts/{attempt_id}/session")
    def session_detail(project_id: str, attempt_id: str, db=DB, user=USER):
        row = db.get(Attempt, attempt_id)
        if row is None or row.project_id != project_id:
            raise Rejected("Attempt not found in this project")
        return report(db, row)
