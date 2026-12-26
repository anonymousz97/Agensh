"""A plan is scoped to one run. Only the operator may turn a proposal into tasks."""

import time

from sqlalchemy import select

from .domain import Rejected, audit, enqueue
from .models import Artifact, Attempt, Project, Task, WorkPlan
from .plan_protocol import Question, parse_reply
from .runs import scoped_run


def project_lock(db, project_id):
    project = db.scalar(select(Project).where(Project.id == project_id).with_for_update())
    if not project:
        raise Rejected("Project not found")


def scoped_plan(db, project_id, plan_id, *, lock=False):
    if lock:
        project_lock(db, project_id)
    query = select(WorkPlan).where(WorkPlan.id == plan_id, WorkPlan.project_id == project_id)
    plan = db.scalar(query.with_for_update() if lock else query)
    if not plan:
        raise Rejected("Plan not found in this project")
    return plan


def ensure_assignment(db, task, run_id, from_plan):
    plan = scoped_plan(db, task.project_id, task.plan_id)
    expected = "planning" if task.plan_step == 0 else "running"
    if plan.run_id != run_id or plan.state != expected:
        raise Rejected("Task does not belong to an active plan in this run")
    if not from_plan and task.status not in ("failed", "cancelled"):
        raise Rejected("Dispatch belongs to the plan. Answer questions or review its proposal first")


def assign(db, run, task, user):
    return enqueue(
        db,
        run.project_id,
        task.id,
        task.version,
        run.runtime,
        f"plan:{task.plan_id}:{task.plan_step}:{task.version}",
        user,
        run.id,
        from_plan=True,
    )


def create(db, project_id, payload, user):
    project_lock(db, project_id)
    existing = db.scalar(
        select(WorkPlan).where(
            WorkPlan.project_id == project_id, WorkPlan.request_key == payload.idempotency_key
        )
    )
    if existing:
        if (existing.created_by, existing.run_id, existing.goal) != (user, payload.run_id, payload.goal):
            raise Rejected("This request key belongs to another plan")
        return existing
    run = scoped_run(db, project_id, payload.run_id, lock=True)
    if run.runtime == "checks":
        raise Rejected("Select a run with an agent to analyze the repository")
    plan = WorkPlan(
        project_id=project_id,
        run_id=run.id,
        request_key=payload.idempotency_key,
        goal=payload.goal,
        created_by=user,
    )
    db.add(plan)
    db.flush()
    task = Task(
        project_id=project_id,
        plan_id=plan.id,
        plan_step=0,
        title="Lập kế hoạch · " + " ".join(plan.goal.split())[:170],
        description=plan.goal,
        agent={"role": "planner", "kind": "research", "complexity": "complex"},
        criteria="Đọc repo và đề xuất công việc có thể kiểm chứng, hoặc hỏi khi thiếu quyết định. Chỉ đọc.",
    )
    db.add(task)
    db.flush()
    attempt = assign(db, run, task, user)
    audit(
        db,
        project_id,
        "plan.requested",
        user,
        {"plan_id": plan.id, "run_id": run.id, "task_id": task.id},
        attempt.id,
    )
    return plan


def receive(db, row):
    """Under the assignment lease, before staging files, checks, or any publication."""
    task = db.get(Task, row.task_id)
    if not task.plan_id or task.project_id != row.project_id or task.status != "running":
        raise Rejected("Expected a running plan task")
    ensure_assignment(db, task, row.run_id, True)
    planning = task.plan_step == 0
    if planning and (row.agent_profile or {}).get("permissions") != "read-only":
        raise Rejected("Planner must be read-only")
    final = db.scalar(
        select(Artifact.text).where(
            Artifact.attempt_id == row.id, Artifact.kind == "agent", Artifact.position == 0
        )
    )
    reply = parse_reply(final, planning=planning)
    if not reply:
        return None
    fields = dict(plan_id=task.plan_id, task_id=task.id, run_id=row.run_id, base_sha=row.base_sha)
    if isinstance(reply, Question):
        task.plan_dialogue = [
            *(task.plan_dialogue or []),
            dict(attempt_id=row.id, question=reply.question, asked_at=time.time()),
        ]
        audit(db, row.project_id, "plan.question", "runner", fields, row.id)
        return "question"
    plan = scoped_plan(db, row.project_id, task.plan_id)
    plan.summary = reply.summary
    plan.steps = [step.model_dump() for step in reply.steps]
    plan.proposal_id = row.id
    plan.state = "review"
    audit(db, row.project_id, "plan.proposed", "runner", {**fields, "count": len(plan.steps)}, row.id)
    return "planned"


def answer(db, plan, payload, user):
    attempt = db.get(Attempt, payload.attempt_id)
    if (
        not attempt
        or attempt.project_id != plan.project_id
        or attempt.run_id != plan.run_id
        or attempt.status != "question"
    ):
        raise Rejected("Question not found in this run")
    task = db.get(Task, attempt.task_id)
    if not task or task.plan_id != plan.id or task.project_id != plan.project_id:
        raise Rejected("Question not found in this plan")
    history = task.plan_dialogue or []
    if not history or history[-1]["attempt_id"] != attempt.id:
        raise Rejected("Refresh the latest question")
    pending = history[-1]
    if "answer" in pending:
        if pending["answer"] == payload.answer and pending["answered_by"] == user:
            return
        raise Rejected("Another response was already recorded")
    if task.status != "question":
        raise Rejected("This task is no longer waiting for an answer")
    run = scoped_run(db, plan.project_id, plan.run_id, lock=True)
    task.plan_dialogue = [
        *history[:-1],
        {**pending, "answer": payload.answer, "answered_by": user, "answered_at": time.time()},
    ]
    task.status = "ready"
    db.flush()
    followup = assign(db, run, task, user)
    audit(
        db,
        plan.project_id,
        "plan.answered",
        user,
        dict(plan_id=plan.id, task_id=task.id, run_id=plan.run_id, previous_id=attempt.id),
        followup.id,
    )
