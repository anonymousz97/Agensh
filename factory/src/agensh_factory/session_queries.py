"""Bounded session history for one assignment. Does not expose raw ACP messages."""

import time

from sqlalchemy import func, select

from .capacity import fresh
from .domain import Rejected
from .models import Attempt, Event, SessionTrace, SessionTurn, serialize


def report(db, row):
    feed = db.get(SessionTrace, row.id)
    if feed and feed.generation != row.generation:
        feed = None
    condition = (Event.attempt_id == row.id, Event.project_id == row.project_id, Event.kind.like("acp.%"))
    total = db.scalar(select(func.count()).select_from(Event).where(*condition))
    partial = bool(row.telemetry_error or not feed)
    state = "unknown"
    turns = []
    count = None
    if feed:
        if feed.closed_at:
            state = "stopped"
        elif row.status == "running" and fresh(row.heartbeat_at, time.time()) and feed.last_seq:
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


def register_sessions(app, DB, USER):
    @app.get("/api/projects/{project_id}/attempts/{attempt_id}/session")
    def session_detail(project_id: str, attempt_id: str, db=DB, user=USER):
        row = db.get(Attempt, attempt_id)
        if row is None or row.project_id != project_id:
            raise Rejected("Attempt not found in this project")
        return report(db, row)
