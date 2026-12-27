"""Operator-facing plan commands. Unapproved drafts and answers are private to operators."""

import time
from typing import Annotated

from fastapi import APIRouter
from pydantic import Field, field_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import defer

from . import plan_recheck, plans, repairs
from . import questions as clarifications
from .agents import Strict
from .domain import Rejected, get_project, get_task
from .models import Attempt, Control, Membership, Run, Task, WorkPlan, present
from .plan_protocol import Proposal, Text, checked
from .runs import scoped_run
from .usage_queries import plan_totals

Id = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Goal(Strict):
    expected_base_sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")
    run_id: Id
    idempotency_key: str = Field(min_length=8, max_length=100)
    goal: Text = Field(max_length=6000)

    @field_validator("goal")
    @classmethod
    def safe(cls, value):
        return checked(value)


class Answer(Strict):
    attempt_id: Id
    answer: Text = Field(max_length=3000)

    @field_validator("answer")
    @classmethod
    def safe(cls, value):
        return checked(value)


class Clarification(Answer):
    reverify: bool = Field(default=False, strict=True)


class PlanAnswer(Clarification):
    repair_integration: bool = Field(default=False, strict=True)


class Approval(Proposal):
    proposal_id: Id
    combine_leaves: bool = Field(default=False, strict=True)
    repair_integration: bool = Field(default=False, strict=True)


class Decision(Strict):
    proposal_id: Id


def overview(plan, run):
    state = run.state
    if run.desired_state == "stopped" and state not in ("failed", "blocked", "stopped"):
        state = "stopping"
    return dict(
        id=plan.id,
        project_id=plan.project_id,
        run_id=plan.run_id,
        run_state=state,
        delivery=run.delivery,
        workflow=run.workflow,
        goal=plan.goal,
        state=plan.state,
        created_at=plan.created_at,
        approved_at=plan.approved_at,
        blocked_reason=plan.blocked_reason,
    )


def latest_attempt(project_id, run_id=None):
    return (
        select(Attempt.id)
        .where(
            Attempt.task_id == Task.id,
            Attempt.project_id == project_id,
            *([Attempt.run_id == run_id] if run_id is not None else []),
        )
        .order_by(Attempt.created_at.desc(), Attempt.id.desc())
        .correlate(Task, WorkPlan)
        .limit(1)
        .scalar_subquery()
    )


def pending_questions(db, user, admin):
    query = (
        select(
            Task.project_id,
            Task.plan_id,
            Task.plan_step,
            Task.title,
            Task.plan_dialogue,
            Attempt.id,
            Run.name,
            Task.id,
            Task.version,
            Attempt.request_version,
        )
        .select_from(Task)
        .outerjoin(WorkPlan, and_(WorkPlan.id == Task.plan_id, WorkPlan.project_id == Task.project_id))
        .join(
            Attempt,
            and_(
                Attempt.task_id == Task.id,
                Attempt.id == latest_attempt(Task.project_id),
            ),
        )
        .outerjoin(Run, and_(Run.id == Attempt.run_id, Run.project_id == Task.project_id))
        .where(
            Task.status == "question",
            Attempt.status == "question",
            or_(
                Task.plan_id.is_(None),
                and_(WorkPlan.run_id == Run.id, Task.plan_step == 0, WorkPlan.state == "planning"),
                and_(WorkPlan.run_id == Run.id, Task.plan_step > 0, WorkPlan.state == "running"),
            ),
            or_(
                Attempt.run_id.is_(None),
                and_(
                    Run.desired_state != "stopped",
                    Run.state.not_in(("stopped", "stopping", "failed", "blocked")),
                    or_(
                        Run.started_at.is_(None),
                        func.coalesce(Run.renewed_at, Run.started_at) + Run.duration > time.time(),
                    ),
                ),
            ),
            select(Control.id).where(Control.id == 1, Control.restore_id.is_(None)).exists(),
        )
    )
    if not admin:
        query = query.join(Membership, Membership.project_id == Task.project_id).where(
            Membership.username == user, Membership.role.in_(("operator", "owner"))
        )
    questions = []
    for project, plan, step, title, history, attempt, run_name, task_id, version, requested in db.execute(
        query
    ):
        latest = history[-1] if history else {}
        if latest.get("attempt_id") == attempt and "answer" not in latest:
            repair = latest.get("kind") == "repair"
            direct = not plan and latest.get("kind") == "clarify"
            if (
                (not plan and not (direct or repair))
                or requested is None
                or version != requested + repairs.FINISHED_VERSION_DELTA
            ):
                continue
            questions.append(
                dict(
                    project_id=project,
                    plan_id=plan,
                    step=step,
                    title=title,
                    attempt_id=attempt,
                    run_name=run_name,
                    asked_at=latest["asked_at"],
                    **(dict(kind=latest["kind"], task_id=task_id) if (repair or direct) else {}),
                )
            )
    return sorted(questions, key=lambda row: (row["asked_at"], row["attempt_id"]), reverse=True)


def detail(db, plan):
    from .agents import routing_context
    from .integration_repair import authorized, can_grant, reader_roles

    run = scoped_run(db, plan.project_id, plan.run_id)
    can_operate = db.info.get("role") in ("operator", "owner")
    delegated = bool(plan.steps and plan.steps[-1].get("repair_integration"))
    items = []
    query = (
        select(Task, Attempt)
        .outerjoin(Attempt, Attempt.id == latest_attempt(plan.project_id, plan.run_id))
        .where(Task.plan_id == plan.id, Task.project_id == plan.project_id)
        .order_by(Task.plan_step)
    )
    for task, attempt in db.execute(query):
        if task.plan_step == len(plan.steps) and plan.steps:
            delegated = authorized(plan, task)
        items.append(
            dict(
                id=task.id,
                position=task.plan_step,
                title=task.title,
                status=task.status,
                attempt_id=attempt.id if attempt else None,
                base_sha=attempt.base_sha if attempt else None,
                head_sha=attempt.head_sha if attempt else None,
                dependencies=task.dependencies,
                dialogue=(task.plan_dialogue or []) if can_operate else [],
                repair=attempt.repair if attempt else None,
                phase=(attempt.flow or {}).get("kind") if attempt else None,
                can_route_repair=can_operate and can_grant(run, plan, task, attempt),
                can_reverify=can_operate and clarifications.can_reverify(attempt),
            )
        )
    visible = can_operate or bool(plan.approved_by)
    return {
        **overview(plan, run),
        "repair_integration": delegated,
        "repair_readers": reader_roles(routing_context(db, plan.project_id), run)
        if can_operate and plan.state == "review"
        else [],
        "summary": plan.summary if visible else None,
        "steps": [{k: v for k, v in s.items() if k != "repair_integration"} for s in plan.steps]
        if visible
        else [],
        "items": items,
        "usage": plan_totals(db, plan),
        "proposal_id": plan.proposal_id,
        "created_by": plan.created_by,
        "approved_by": plan.approved_by,
        "dispatch_by": plan.dispatch_by,
    }


def register_plans(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}/plans", tags=["plans"])

    @app.get("/api/pending-plan-questions", tags=["plans"])
    def pending_plan_questions(db=DB, user=USER):
        return {"username": user, "questions": pending_questions(db, user, db.info["admin"])}

    task_url = "/api/projects/{project_id}/attempts/{attempt_id}/question"

    @app.get(task_url, tags=["tasks"])
    def task_question(project_id: str, attempt_id: Id, db=DB, user=USER):
        row, task, message = clarifications.record(db, project_id, attempt_id)
        clarifications.pending(db, row, task, message)
        blocked = None
        try:
            clarifications.available(db, settings, row)
        except Rejected as exc:
            blocked = str(exc)
        return dict(
            task_id=task.id,
            title=task.title,
            question=message["question"],
            blocked=blocked,
            can_reverify=clarifications.can_reverify(row),
            head_sha=row.flow["head_sha"] if clarifications.can_reverify(row) else None,
            failures=[],
        )

    @app.post(task_url, status_code=202, tags=["tasks"])
    def answer_task_question(project_id: str, attempt_id: Id, payload: Clarification, db=DB, user=USER):
        if payload.attempt_id != attempt_id:
            raise Rejected("Refresh the latest task question")
        db.get(Control, 1, with_for_update=True)
        plans.project_lock(db, project_id)
        clarifications.resume(db, settings, *clarifications.record(db, project_id, attempt_id), payload, user)
        return {"status": "answered"}

    def repair_attempt(db, project_id, attempt_id):
        row = db.get(Attempt, attempt_id)
        if not row or row.project_id != project_id:
            raise Rejected("Repair question not found in this project")
        return row, get_task(db, project_id, row.task_id)

    repair_url = "/api/projects/{project_id}/attempts/{attempt_id}/repair-question"

    @app.get(repair_url, tags=["plans"])
    def repair_question(project_id: str, attempt_id: Id, db=DB, user=USER):
        row, task = repair_attempt(db, project_id, attempt_id)
        message = repairs.pending(task, row)
        project = get_project(db, project_id)
        run = scoped_run(db, project_id, row.run_id) if row.run_id else None
        blocked = None
        try:
            if db.get(Control, 1).restore_id or not repairs.run_open(run):
                raise Rejected("Run or restore state prevents continuation")
            repairs.verify_pin(settings, project, repairs.pin(row))
            if not repairs.published_failure(db, settings, project, task, run, row):
                raise Rejected("Acceptance policy or check evidence changed")
            if reason := repairs.model_block(db, row, run):
                raise Rejected(reason)
        except Rejected as error:
            blocked = str(error)
        return dict(
            task_id=task.id,
            title=task.title,
            question=message["question"],
            head_sha=row.head_sha,
            failures=repairs.failures(db, row),
            blocked=blocked,
        )

    @app.post(repair_url, status_code=202, tags=["plans"])
    def answer_repair_question(project_id: str, attempt_id: Id, payload: Answer, db=DB, user=USER):
        if payload.attempt_id != attempt_id:
            raise Rejected("Refresh the latest repair question")
        db.get(Control, 1, with_for_update=True)
        plans.project_lock(db, project_id)
        row, task = repair_attempt(db, project_id, attempt_id)
        return repairs.answer(db, settings, get_project(db, project_id), task, row, payload, user)

    @router.post("", status_code=201)
    def create_plan(project_id: str, payload: Goal, db=DB, user=USER):
        return detail(db, plans.create(db, project_id, payload, user, settings))

    @router.get("")
    def list_plans(project_id: str, run_id: Id | None = None, db=DB, user=USER):
        get_project(db, project_id)
        query = (
            select(WorkPlan, Run.state, Run.desired_state, Run.workflow, Run.delivery)
            .join(Run, Run.id == WorkPlan.run_id)
            .where(WorkPlan.project_id == project_id, Run.project_id == project_id)
        )
        if run_id:
            scoped_run(db, project_id, run_id)
            query = query.where(WorkPlan.run_id == run_id)
        # A stopped local run can still have a final, owner-reviewable delivery.
        # Rank it before archived plans, even when the project has more than 100 plans.
        local_review = and_(
            WorkPlan.state == "running",
            Run.delivery == "local",
            Run.workflow.in_(("integrated", "parallel")),
            select(Task.id)
            .where(
                Task.project_id == project_id,
                Task.plan_id == WorkPlan.id,
                Task.plan_step > 0,
                Task.status == "review",
            )
            .exists(),
        )
        query = (
            query.options(defer(WorkPlan.steps), defer(WorkPlan.summary))
            .order_by(
                or_(
                    local_review,
                    WorkPlan.state.in_(("planning", "review", "running")) & (Run.desired_state != "stopped"),
                ).desc(),
                WorkPlan.created_at.desc(),
                WorkPlan.id.desc(),
            )
            .limit(100)
        )
        results = {
            row.WorkPlan.id: {
                **overview(row.WorkPlan, row),
                "total": 0,
                "done": 0,
                "staged": 0,
                "ready_for_review": 0,
                "questions": 0,
                "failed": 0,
                "planner_status": None,
            }
            for row in db.execute(query)
        }
        if results:
            for key, position, status, accepted in db.execute(
                select(Task.plan_id, Task.plan_step, Task.status, Task.accepted_attempt_id).where(
                    Task.project_id == project_id, Task.plan_id.in_(list(results))
                )
            ):
                info = results[key]
                if position:
                    info["total"] += 1
                    info["done"] += int(status == "done" and bool(accepted))
                    info["staged"] += int(status == "staged")
                    info["ready_for_review"] += int(status == "review")
                else:
                    info["planner_status"] = status
                info["questions"] += int(status == "question")
                info["failed"] += int(status in ("failed", "blocked", "cancelled"))
        return list(results.values())

    @router.get("/{plan_id}")
    def plan_detail(project_id: str, plan_id: Id, db=DB, user=USER):
        plan = plans.scoped_plan(db, project_id, plan_id)
        result = detail(db, plan)
        if db.info.get("role") == "owner" and any(item["status"] == "review" for item in result["items"]):
            run = scoped_run(db, project_id, plan.run_id)
            if run.delivery == "local":
                result["mirror_sha"] = plan_recheck.current(settings, get_project(db, project_id))
        return result

    @router.post("/{plan_id}/recheck", status_code=202)
    def recheck_plan(project_id: str, plan_id: Id, payload: plan_recheck.Refresh, db=DB, user=USER):
        plan = plans.scoped_plan(db, project_id, plan_id, lock=True)
        return present(db, plan_recheck.request(db, settings, plan, payload, user))

    @router.post("/{plan_id}/answers", status_code=202)
    def answer_question(project_id: str, plan_id: Id, payload: PlanAnswer, db=DB, user=USER):
        db.get(Control, 1, with_for_update=True)
        plan = plans.scoped_plan(db, project_id, plan_id, lock=True)
        plans.answer(db, settings, plan, payload, user)
        return detail(db, plan)

    @router.post("/{plan_id}/approve")
    def approve_plan(project_id: str, plan_id: Id, payload: Approval, db=DB, user=USER):
        plan = plans.scoped_plan(db, project_id, plan_id, lock=True)
        plans.approve(db, settings, plan, payload, user)
        return detail(db, plan)

    @router.post("/{plan_id}/discard")
    def discard_plan(project_id: str, plan_id: Id, payload: Decision, db=DB, user=USER):
        plan = plans.scoped_plan(db, project_id, plan_id, lock=True)
        plans.discard(db, plan, payload, user)
        return detail(db, plan)

    @router.post("/{plan_id}/resume")
    def resume_plan(project_id: str, plan_id: Id, db=DB, user=USER):
        plan = plans.scoped_plan(db, project_id, plan_id, lock=True)
        plans.resume(db, plan, user)
        return detail(db, plan)

    app.include_router(router)
