"""A plan is scoped to one run. Only the operator may turn a proposal into tasks."""

import time

from sqlalchemy import select

from . import questions, repairs, staging
from .agents import requested_runtime
from .domain import Rejected, audit, enqueue
from .models import Artifact, Attempt, Project, Task, WorkPlan
from .plan_protocol import InvalidReply, Question, parse_reply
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


def create(db, project_id, payload, user, settings):
    project_lock(db, project_id)
    existing = db.scalar(
        select(WorkPlan).where(
            WorkPlan.project_id == project_id, WorkPlan.request_key == payload.idempotency_key
        )
    )
    if existing:
        if (existing.created_by, existing.run_id, existing.goal) != (user, payload.run_id, payload.goal):
            raise Rejected("This request key belongs to another plan")
        if payload.expected_base_sha:
            first = db.scalar(
                select(Attempt).where(
                    Attempt.project_id == project_id,
                    Attempt.run_id == existing.run_id,
                    Attempt.idempotency_key == f"plan:{existing.id}:0:1",
                )
            )
            if not first or first.base_sha != payload.expected_base_sha:
                raise Rejected("This request key belongs to another preview")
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
    if payload.expected_base_sha:
        from .readiness import confirm_base

        attempt.base_sha = confirm_base(settings, db.get(Project, project_id), payload.expected_base_sha)
    audit(
        db,
        project_id,
        "plan.requested",
        user,
        {"plan_id": plan.id, "run_id": run.id, "task_id": task.id},
        attempt.id,
    )
    return plan


def consume(runner, db, row, *, unchanged):
    """Finish a non-delivery turn without committing, running checks or publishing a PR."""
    try:
        state = receive(db, row, unchanged=unchanged)
    except InvalidReply:
        task = db.get(Task, row.task_id)
        if task.plan_step != 0:
            state = questions.store(
                db, task, row, "Agent cần làm rõ yêu cầu. Bạn có thể xác nhận phạm vi công việc?"
            )
        elif row.idempotency_key.startswith("format:"):
            state = questions.store(
                db,
                task,
                row,
                "Planner đã thử lại nhưng đề xuất chưa đúng định dạng. Bạn muốn điều chỉnh mục tiêu thế nào trước khi phân tích tiếp?",
            )
        else:
            row.error = "Invalid plan response"
            runner.finish(db, row, "failed")
            run = scoped_run(db, row.project_id, row.run_id, lock=True)
            if (
                runner.stopping.is_set()
                or not repairs.run_open(run)
                or not repairs.can_assign(db, runner.settings, row.project_id, row.requested_by)
            ):
                return True
            try:
                with db.begin_nested():
                    child = enqueue(
                        db,
                        row.project_id,
                        task.id,
                        task.version,
                        requested_runtime(row),
                        "format:" + row.id,
                        row.requested_by,
                        row.run_id,
                        from_plan=True,
                        pinned_agent=(row.agent_role, row.agent_profile),
                    )
                    child.base_sha = row.base_sha
                    audit(
                        db,
                        row.project_id,
                        "plan.format_retry",
                        "runner",
                        dict(previous_id=row.id, plan_id=task.plan_id),
                        child.id,
                    )
            except Rejected as exc:
                audit(db, row.project_id, "plan.format_blocked", "runner", dict(reason=str(exc)), row.id)
            return True
    if not state:
        return False
    runner.finish(db, row, state)
    return True


def receive(db, row, *, unchanged=False):
    """Under the assignment lease, before staging files, checks, or any publication."""
    task = db.get(Task, row.task_id)
    if not task or task.project_id != row.project_id or task.status != "running":
        raise Rejected("Expected a running plan task")
    if task.plan_id:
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
    if not reply and unchanged:
        reply = questions.no_change(task, row, final)
    if not reply:
        return None
    fields = dict(plan_id=task.plan_id, task_id=task.id, run_id=row.run_id, base_sha=row.base_sha)
    if isinstance(reply, Question):
        return questions.store(db, task, row, reply.question)
    plan = scoped_plan(db, row.project_id, task.plan_id)
    plan.summary = reply.summary
    plan.steps = [step.model_dump() for step in reply.steps]
    plan.proposal_id = row.id
    plan.state = "review"
    audit(db, row.project_id, "plan.proposed", "runner", {**fields, "count": len(plan.steps)}, row.id)
    return "planned"


def answer(db, settings, plan, payload, user):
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
    allow_repair = getattr(payload, "repair_integration", False)
    reverify = getattr(payload, "reverify", False)
    if pending.get("kind") == "repair":
        if allow_repair or reverify:
            raise Rejected("Cannot change the agent for a test suite repair")
        return repairs.answer(db, settings, db.get(Project, plan.project_id), task, attempt, payload, user)
    if "answer" in pending:
        if (
            pending["answer"] == payload.answer
            and pending["answered_by"] == user
            and bool(pending.get("repair_integration")) == allow_repair
            and bool(pending.get("reverify")) == reverify
        ):
            return
        raise Rejected("Another response was already recorded")
    questions.pending(db, attempt, task, pending)
    run = scoped_run(db, plan.project_id, plan.run_id, lock=True)
    from .integration_repair import can_grant

    eligible = can_grant(run, plan, task, attempt)
    if reverify:
        if allow_repair or not questions.can_reverify(attempt):
            raise Rejected("A read-only recheck requires a failed Tester question and no repair grant")
        pending = {**pending, "reverify": True}
    elif allow_repair:
        if not eligible:
            raise Rejected("Only an outstanding read-only integration defect can be returned to a Developer")
        pending = {**pending, "repair_integration": True}
    elif eligible and attempt.flow["kind"] == "qa":
        raise Rejected("Choose a read-only recheck or approve the Developer repair to proceed")
    task.plan_dialogue = [
        *history[:-1],
        {**pending, "answer": payload.answer, "answered_by": user, "answered_at": time.time()},
    ]
    task.status = "ready"
    db.flush()
    if attempt.repair or attempt.flow:
        questions.available(db, settings, attempt)
        followup = questions.followup(db, settings, attempt, task, run, user)
    else:
        followup = assign(db, run, task, user)
    audit(
        db,
        plan.project_id,
        "plan.answered",
        user,
        dict(plan_id=plan.id, task_id=task.id, run_id=plan.run_id, previous_id=attempt.id),
        followup.id,
    )


def proposal_matches(plan, proposal_id):
    if plan.proposal_id != proposal_id:
        raise Rejected("The proposed plan changed. Review the latest version")


def approve(db, settings, plan, payload, user):
    from .agents import resolve_agent, routing_context
    from .models import identifier

    proposal_matches(plan, payload.proposal_id)
    run = scoped_run(db, plan.project_id, plan.run_id, lock=True)
    steps = [step.model_dump() for step in payload.steps]
    join = staging.combine(steps) if run.workflow == "parallel" else None
    if bool(join) != payload.combine_leaves:
        raise Rejected("Confirm the additional integration step for independent branches")
    if join:
        steps.append(join)
    if getattr(payload, "repair_integration", False):
        from .integration_repair import eligible

        if not eligible(run, steps):
            raise Rejected("Integration repair requires a local final check and an approved Developer input")
        steps[-1]["repair_integration"] = True
    if plan.approved_by:
        if (plan.approved_by, plan.summary, plan.steps) == (user, payload.summary, steps):
            return
        raise Rejected("A different decision was already recorded")
    if plan.state != "review":
        raise Rejected("Plan is not awaiting approval")
    if run.state not in ("running", "paused") or run.desired_state == "stopped":
        raise Rejected("Start or resume an active run before approving a plan")
    if run.workflow in staging.COMBINED:
        staging.current_proposal(db, settings, plan)
    context = routing_context(db, plan.project_id)
    if steps[-1].get("repair_integration"):
        from .integration_repair import reader_roles

        if steps[-1]["role"] not in reader_roles(context, run):
            raise Rejected("Require a writable Developer and a read-only integration role")
    tasks = []
    for n, step in enumerate(steps, 1):
        selection = {"role": step["role"]} if step["role"] else None
        if step is join:
            selection["kind"] = "review"
        # Reject impossible assignments, including the dependent steps, before writing anything.
        resolve_agent(context, selection, run, run.runtime)
        tasks.append(
            Task(
                id=identifier(),
                project_id=plan.project_id,
                plan_id=plan.id,
                plan_step=n,
                title=step["title"],
                description=step["description"],
                criteria=step["criteria"],
                agent=selection,
                dependencies=[tasks[ref - 1].id for ref in step["depends_on"]],
            )
        )
    plan.approved_by, plan.dispatch_by, plan.approved_at = user, user, time.time()
    plan.state, plan.summary, plan.steps = "running", payload.summary, steps
    db.add_all(tasks)
    db.flush()
    fields = {"plan_id": plan.id, "run_id": plan.run_id}
    audit(db, plan.project_id, "plan.approved", user, {**fields, "count": len(tasks)}, plan.proposal_id)
    for task in tasks:
        audit(db, plan.project_id, "task.created", user, {**fields, "task_id": task.id, "title": task.title})
        if not task.dependencies and (run.workflow != "integrated" or task.plan_step == 1):
            assign(db, run, task, user)


def discard(db, plan, payload, user):
    proposal_matches(plan, payload.proposal_id)
    if plan.state == "discarded":
        return
    if plan.state != "review":
        raise Rejected("Only a pending proposal may be discarded")
    plan.state = "discarded"
    audit(
        db,
        plan.project_id,
        "plan.discarded",
        user,
        {"plan_id": plan.id, "run_id": plan.run_id},
        plan.proposal_id,
    )


def context(db, task):
    if not task.plan_id or task.plan_step is None:
        return None
    plan = scoped_plan(db, task.project_id, task.plan_id)
    if task.plan_step == 0:
        run = scoped_run(db, plan.project_id, plan.run_id)
        return {"workflow": run.workflow, "workers": run.workers}
    planner = db.scalar(
        select(Task).where(Task.plan_id == plan.id, Task.project_id == task.project_id, Task.plan_step == 0)
    )
    result = dict(goal=plan.goal, summary=plan.summary, decisions=planner.plan_dialogue or [])
    if scoped_run(db, plan.project_id, plan.run_id).workflow == "parallel":
        result["total_steps"] = len(plan.steps)
        numbers = plan.steps[task.plan_step - 1]["depends_on"]
        if task.plan_step == len(plan.steps):
            numbers = range(1, task.plan_step)
        else:
            # The checkout includes the full ancestry of each input, but not
            # independent siblings. Do not charge each reviewer for the whole DAG.
            included = {task.plan_step}
            for n in range(task.plan_step, 0, -1):
                if n in included:
                    included.update(plan.steps[n - 1]["depends_on"])
            result["outside"] = [
                dict(step=n, title=step["title"][:90])
                for n, step in enumerate(plan.steps, 1)
                if n not in included
            ]
        if numbers:
            # Give both the developer and the independent tester bounded acceptance context.
            limit = min(1500, 6000 // len(numbers))
            result["inputs"] = [
                dict(step=n, title=plan.steps[n - 1]["title"], criteria=plan.steps[n - 1]["criteria"][:limit])
                for n in numbers
            ]
    return result


def can_dispatch(db, settings, plan):
    from .models import Membership

    if plan.dispatch_by == settings.username:
        return True
    grant = db.get(Membership, (plan.project_id, plan.dispatch_by))
    return bool(grant and grant.username == plan.dispatch_by and grant.role in ("operator", "owner"))


def advance(db, settings):
    """Runner holds the project locks. Only schedule newly unblocked steps here."""
    from sqlalchemy import and_

    from .models import Run

    pairs = db.execute(
        select(WorkPlan, Run)
        .join(Run, and_(Run.id == WorkPlan.run_id, Run.project_id == WorkPlan.project_id))
        .where(WorkPlan.state == "running", Run.state.in_(("running", "paused")))
        .order_by(WorkPlan.approved_at, WorkPlan.id)
    ).all()
    for plan, run in pairs:
        rows = db.execute(
            select(Task, Attempt.id)
            .outerjoin(
                Attempt,
                and_(
                    Attempt.id == Task.accepted_attempt_id,
                    Attempt.task_id == Task.id,
                    Attempt.project_id == plan.project_id,
                    Attempt.run_id == run.id,
                    Attempt.status == "accepted",
                ),
            )
            .where(Task.plan_id == plan.id, Task.project_id == plan.project_id, Task.plan_step > 0)
            .order_by(Task.plan_step)
        ).all()
        done = {task.id for task, proof in rows if task.status == "done" and proof}
        fields = {"run_id": run.id, "plan_id": plan.id}
        if len(done) == len(plan.steps):
            plan.state, plan.blocked_reason = "completed", None
            audit(db, plan.project_id, "plan.completed", "runner", fields)
            continue
        if run.state != "running" or run.desired_state != "running" or plan.blocked_reason:
            continue
        if run.workflow == "integrated":
            # Within one plan serialize commits. Unrelated plans remain schedulable in parallel.
            next_step = next((t for t, _ in rows if t.status != "staged"), None)
            ready = [next_step] if next_step and next_step.status == "backlog" else []
        else:
            available = done
            if run.workflow == "parallel":
                available = {t.id for t, _ in rows if t.status == "staged" and t.staged_attempt_id}
            ready = [
                task
                for task, _ in rows
                if task.status == "backlog" and available.issuperset(task.dependencies)
            ]
        if not ready:
            continue
        try:
            if not can_dispatch(db, settings, plan):
                raise Rejected("The approving operator no longer has project access")
            if run.workflow in staging.COMBINED:
                staging.current_proposal(db, settings, plan)
            for task in ready:
                assign(db, run, task, plan.dispatch_by)
        except Rejected as error:
            plan.blocked_reason = str(error)[:240]
            audit(db, plan.project_id, "plan.blocked", "runner", fields)


def resume(db, plan, user):
    if plan.state != "running" or not plan.blocked_reason:
        raise Rejected("No blocked plan to resume")
    plan.dispatch_by = user
    plan.blocked_reason = None
    audit(db, plan.project_id, "plan.resumed", user, {"run_id": plan.run_id, "plan_id": plan.id})
