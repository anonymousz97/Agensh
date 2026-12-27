"""Project history pages ordered by descending creation time and ID."""

import json
import math
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from itsdangerous import BadData, URLSafeSerializer
from sqlalchemy import and_, func, or_, select

from . import check_quality, verification
from .agents import preview, routing_context
from .attempt_pages import attempt_summary, history_items, with_sync_run
from .domain import Rejected, get_project, get_task
from .models import Attempt, Event, Run, Task, Usage, present
from .runs import scoped_run

Limit = Annotated[int, Query(ge=1, le=100)]
Cursor = Annotated[str | None, Query(min_length=1, max_length=1024)]


def _boundary(signer, cursor):
    try:
        created_at, row_id = signer.loads(cursor)
        if (
            type(created_at) not in (int, float)
            or not math.isfinite(created_at)
            or not isinstance(row_id, str)
            or not 1 <= len(row_id) <= 32
            # Reject alternate encodings of the same signature.
            or signer.dumps([created_at, row_id]) != cursor
        ):
            raise ValueError
    except (BadData, ValueError, TypeError, OverflowError):
        raise HTTPException(422, "Invalid history page cursor") from None
    return created_at, row_id


def _run_totals(db, project_id, items):
    query = (
        select(Usage.run_id, func.sum(Usage.input_tokens + Usage.output_tokens))
        .where(
            Usage.project_id == project_id,
            Usage.run_id.in_([item["id"] for item in items]),
            Usage.final_evaluation.is_(False),
        )
        .group_by(Usage.run_id)
    )
    totals = {run_id: int(total or 0) for run_id, total in db.execute(query)}
    for item in items:
        item["used_tokens"] = totals.get(item["id"], 0)


def _latest_attempt_id(project_id):
    return (
        select(Attempt.id)
        .where(
            Attempt.task_id == Task.id,
            Attempt.project_id == project_id,
        )
        .order_by(Attempt.created_at.desc(), Attempt.id.desc())
        .limit(1)
        .correlate(Task)
        .scalar_subquery()
    )


def _deliveries(db, project_id, items):
    # Use one index lookup per task in SQL without issuing N HTTP/DB calls.
    latest = _latest_attempt_id(project_id)
    ids = [
        key
        for key in db.scalars(
            select(latest)
            .select_from(Task)
            .where(Task.id.in_([item["id"] for item in items]), Task.project_id == project_id)
        )
        if key
    ]
    deliveries = {}
    if ids:
        versions = {item["id"]: item["version"] for item in items}
        query = select(Attempt).where(Attempt.id.in_(ids), Attempt.project_id == project_id)
        rows = db.execute(with_sync_run(query)).all()
        transitions = verification.legacy_transitions(db, project_id, (row for row, _ in rows))
        deliveries = {
            row.task_id: {
                **attempt_summary(db, row, name),
                **verification.retry_options(db, row, versions[row.task_id], transitions=transitions),
            }
            for row, name in rows
        }
    dependencies = {key for item in items for key in item["dependencies"]}
    complete = set()
    staged = {}
    if dependencies:
        for dependency, plan_id, state, accepted, pending in db.execute(
            select(
                Task.id, Task.plan_id, Task.status, Task.accepted_attempt_id, Task.staged_attempt_id
            ).where(Task.project_id == project_id, Task.id.in_(dependencies))
        ):
            if state == "done" and accepted:
                complete.add(dependency)
            elif state == "staged" and pending and plan_id:
                staged[dependency] = plan_id
    for item in items:
        item["delivery"] = deliveries.get(item["id"])
        item["blocked_by"] = [
            key
            for key in item["dependencies"]
            if key not in complete and not (item.get("plan_id") and staged.get(key) == item["plan_id"])
        ]


def register_history_routes(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["history"])

    def page(
        db,
        model,
        project_id,
        limit,
        cursor,
        *,
        status=None,
        run_id=None,
        search=None,
        with_delivery=False,
        deliverables_only=False,
    ):
        get_project(db, project_id)
        query = select(model).where(model.project_id == project_id)
        if deliverables_only:
            query = query.where(or_(Task.plan_step.is_(None), Task.plan_step > 0))
        if status is not None:
            query = query.where(Task.status == status)
        if search:
            # Match the run name from the same latest delivery used by the task list.
            query = with_sync_run(query.outerjoin(Attempt, Attempt.id == _latest_attempt_id(project_id)))
            query = query.with_only_columns(Task)
            query = query.where(
                or_(
                    Task.title.icontains(search, autoescape=True),
                    Task.id.startswith(search, autoescape=True),
                    Run.name.icontains(search, autoescape=True),
                )
            )
        if run_id is not None:
            scoped_run(db, project_id, run_id)
            attempts = select(Attempt.id).where(Attempt.project_id == project_id, Attempt.run_id == run_id)
            query = query.where(
                or_(Event.detail["run_id"].as_string() == run_id, Event.attempt_id.in_(attempts))
            )

        # Bind the signature to the full scope while allowing a different limit on continuation.
        salt = json.dumps(["factory-history-v1", model.__tablename__, project_id, status, run_id, search])
        signer = URLSafeSerializer(settings.signing_key, salt=salt + "-work" if deliverables_only else salt)
        if cursor is not None:
            created_at, row_id = _boundary(signer, cursor)
            query = query.where(
                or_(model.created_at < created_at, and_(model.created_at == created_at, model.id < row_id))
            )

        rows = list(db.scalars(query.order_by(model.created_at.desc(), model.id.desc()).limit(limit + 1)))
        next_cursor = None
        if len(rows) > limit:
            rows.pop()
            next_cursor = signer.dumps([rows[-1].created_at, rows[-1].id])
        items = [present(db, row) for row in rows]
        if model is Run and items:
            _run_totals(db, project_id, items)
        if model is Task and with_delivery and items:
            _deliveries(db, project_id, items)
        return {"items": items, "next_cursor": next_cursor}

    @router.get("/tasks/page")
    def paginated_tasks(
        project_id: str,
        status: str | None = Query(default=None, min_length=1, max_length=20),
        search: str | None = Query(default=None, min_length=1, max_length=200),
        with_delivery: bool = False,
        deliverables_only: bool = False,
        with_agent: bool = False,
        agent_run_id: str | None = Query(default=None, min_length=1, max_length=32),
        limit: Limit = 50,
        cursor: Cursor = None,
        db=DB,
        user=USER,
    ):
        result = page(
            db,
            Task,
            project_id,
            limit,
            cursor,
            status=status,
            search=search,
            with_delivery=with_delivery,
            deliverables_only=deliverables_only,
        )
        if with_agent:
            run = scoped_run(db, project_id, agent_run_id) if agent_run_id else None
            if not run or run.runtime != "checks":
                context = routing_context(db, project_id)
                suite = check_quality.Suite((run or get_project(db, project_id)).checks)
                for item in result["items"]:
                    if not item.get("plan_id") and item["status"] in (
                        "backlog",
                        "ready",
                        "failed",
                        "cancelled",
                    ):
                        try:
                            item["check_advice"] = suite.assess(
                                check_quality.mentioned(item["title"], item["description"], item["criteria"])
                            )
                            item["assignment"] = preview(
                                context, item["agent"], run, admin=db.info.get("admin")
                            )
                        except Rejected as error:
                            item["assignment"] = {"error": str(error)}
        return result

    @router.get("/runs/page")
    def paginated_runs(project_id: str, limit: Limit = 50, cursor: Cursor = None, db=DB, user=USER):
        return page(db, Run, project_id, limit, cursor)

    @router.get("/events/page")
    def paginated_events(
        project_id: str,
        run_id: str | None = Query(default=None, min_length=1, max_length=32),
        limit: Limit = 50,
        cursor: Cursor = None,
        db=DB,
        user=USER,
    ):
        return page(db, Event, project_id, limit, cursor, run_id=run_id)

    @router.get("/tasks/{task_id}")
    def task_detail(project_id: str, task_id: str, db=DB, user=USER):
        row = present(db, get_task(db, project_id, task_id))
        _deliveries(db, project_id, [row])
        return row

    @router.get("/runs/{run_id}")
    def selected_run(project_id: str, run_id: str, db=DB, user=USER):
        item = present(db, scoped_run(db, project_id, run_id))
        _run_totals(db, project_id, [item])
        return item

    @router.get("/attempts/live")
    def live_attempts(
        project_id: str,
        ids: Annotated[list[str], Query(min_length=1, max_length=100)],
        run_id: str | None = None,
        with_task_title: bool = False,
        db=DB,
        user=USER,
    ):
        get_project(db, project_id)
        if any(len(value) != 32 for value in ids):
            raise HTTPException(422, "Invalid attempt IDs")
        query = select(Attempt).where(Attempt.project_id == project_id, Attempt.id.in_(ids))
        if run_id is not None:
            scoped_run(db, project_id, run_id)
            query = query.where(Attempt.run_id == run_id)
        return history_items(db, query, with_task_title=with_task_title)

    app.include_router(router)
