"""Operator-facing plan commands. Unapproved drafts and answers are private to operators."""

from typing import Annotated

from fastapi import APIRouter
from pydantic import Field, field_validator
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import defer

from . import plan_recheck, plans
from .agents import Strict
from .domain import get_project
from .models import Attempt, Control, Membership, Run, Task, WorkPlan, present
from .plan_protocol import Proposal, Text, checked
from .runs import scoped_run
from .usage_queries import plan_totals

Id = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Goal(Strict):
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


class Approval(Proposal):
    proposal_id: Id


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
        goal=plan.goal,
        state=plan.state,
        created_at=plan.created_at,
        approved_at=plan.approved_at,
        blocked_reason=plan.blocked_reason,
    )


def latest_attempt(project_id, run_id):
    return (
        select(Attempt.id)
        .where(Attempt.task_id == Task.id, Attempt.project_id == project_id, Attempt.run_id == run_id)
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
        )
        .select_from(Task)
        .join(WorkPlan, and_(WorkPlan.id == Task.plan_id, WorkPlan.project_id == Task.project_id))
        .join(Run, and_(Run.id == WorkPlan.run_id, Run.project_id == Task.project_id))
        .join(
            Attempt,
            and_(
                Attempt.task_id == Task.id,
                Attempt.id == latest_attempt(WorkPlan.project_id, WorkPlan.run_id),
            ),
        )
        .where(
            Task.status == "question",
            Attempt.status == "question",
            or_(
                and_(Task.plan_step == 0, WorkPlan.state == "planning"),
                and_(Task.plan_step > 0, WorkPlan.state == "running"),
            ),
            Run.desired_state != "stopped",
            Run.state.not_in(("stopped", "stopping", "failed", "blocked")),
            select(Control.id).where(Control.id == 1, Control.restore_id.is_(None)).exists(),
        )
    )
    if not admin:
        query = query.join(Membership, Membership.project_id == Task.project_id).where(
            Membership.username == user, Membership.role.in_(("operator", "owner"))
        )
    questions = []
    for project, plan, step, title, history, attempt, run_name in db.execute(query):
        latest = history[-1] if history else {}
        if latest.get("attempt_id") == attempt and "answer" not in latest:
            questions.append(
                dict(
                    project_id=project,
                    plan_id=plan,
                    step=step,
                    title=title,
                    attempt_id=attempt,
                    run_name=run_name,
                    asked_at=latest["asked_at"],
                )
            )
    return sorted(questions, key=lambda row: (row["asked_at"], row["attempt_id"]), reverse=True)


def detail(db, plan):
    can_operate = db.info.get("role") in ("operator", "owner")
    items = []
    query = (
        select(Task, Attempt)
        .outerjoin(Attempt, Attempt.id == latest_attempt(plan.project_id, plan.run_id))
        .where(Task.plan_id == plan.id, Task.project_id == plan.project_id)
        .order_by(Task.plan_step)
    )
    for task, attempt in db.execute(query):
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
            )
        )
    visible = can_operate or bool(plan.approved_by)
    return {
        **overview(plan, scoped_run(db, plan.project_id, plan.run_id)),
        "summary": plan.summary if visible else None,
        "steps": plan.steps if visible else [],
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

    @router.post("", status_code=201)
    def create_plan(project_id: str, payload: Goal, db=DB, user=USER):
        return detail(db, plans.create(db, project_id, payload, user))

    @router.get("")
    def list_plans(project_id: str, run_id: Id | None = None, db=DB, user=USER):
        get_project(db, project_id)
        query = (
            select(WorkPlan, Run.state, Run.desired_state)
            .join(Run, Run.id == WorkPlan.run_id)
            .where(WorkPlan.project_id == project_id, Run.project_id == project_id)
        )
        if run_id:
            scoped_run(db, project_id, run_id)
            query = query.where(WorkPlan.run_id == run_id)
        query = (
            query.options(defer(WorkPlan.steps), defer(WorkPlan.summary))
            .order_by(
                (
                    WorkPlan.state.in_(("planning", "review", "running")) & (Run.desired_state != "stopped")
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
    def answer_question(project_id: str, plan_id: Id, payload: Answer, db=DB, user=USER):
        plan = plans.scoped_plan(db, project_id, plan_id, lock=True)
        plans.answer(db, plan, payload, user)
        return detail(db, plan)

    @router.post("/{plan_id}/approve")
    def approve_plan(project_id: str, plan_id: Id, payload: Approval, db=DB, user=USER):
        plan = plans.scoped_plan(db, project_id, plan_id, lock=True)
        plans.approve(db, plan, payload, user)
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
