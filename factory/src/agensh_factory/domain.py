"""Task transitions and command outbox use database compare-and-swap, not prompt claims."""

import time

from sqlalchemy import select, update

from .models import PR_DELIVERIES, Attempt, Control, Event, Project, Task, WorkerSnapshot


class Rejected(ValueError):
    pass


class ClaimCollision(Rejected):
    def __init__(self, attempt):
        super().__init__("Another command owns this task. See Conflicts for details")
        self.attempt = attempt


def audit(db, project_id, kind, actor, detail=None, attempt_id=None):
    db.add(Event(project_id=project_id, kind=kind, actor=actor, detail=detail or {}, attempt_id=attempt_id))


def get_project(db, project_id):
    project = db.get(Project, project_id)
    if project is None:
        raise Rejected("Project not found")
    return project


def get_task(db, project_id, task_id):
    task = db.get(Task, task_id)
    if task is None or task.project_id != project_id:
        raise Rejected("Task not found in this project")
    return task


def dependencies(db, project_id, values, task_id=None):
    values = list(dict.fromkeys(values))
    if task_id in values:
        raise Rejected("A task cannot depend on itself")
    for value in values:
        task = get_task(db, project_id, value)
        pending, seen = list(task.dependencies), set()
        while pending:
            item = pending.pop()
            if item == task_id:
                raise Rejected("Dependency cycle")
            if item not in seen:
                seen.add(item)
                pending.extend(get_task(db, project_id, item).dependencies)
    return values


def worker_harness(db):
    heartbeat = control(db).runner_heartbeat
    snapshot = db.get(WorkerSnapshot, 3)
    now = time.time()
    online = heartbeat is not None and 0 <= now - heartbeat < 15
    if not online or not snapshot or not 0 <= now - snapshot.observed_at < 90:
        return online, None, None
    return online, snapshot.samples.get("codex"), snapshot.samples.get("version")


def ensure_unclaimed(db, task):
    if task.status in ("assigned", "running", "blocked", "review"):
        current = db.scalar(
            select(Attempt)
            .where(
                Attempt.task_id == task.id,
                Attempt.project_id == task.project_id,
                Attempt.status.in_(("queued", "running", "unknown", "review", "accepting")),
            )
            .order_by(Attempt.created_at.desc(), Attempt.id.desc())
            .limit(1)
        )
        if current:
            raise ClaimCollision(current)


def enqueue(
    db,
    project_id,
    task_id,
    version,
    runtime,
    key,
    actor,
    run_id=None,
    agent_revision=None,
    *,
    from_plan=False,
    repair=None,
    flow=None,
    independent_qa=False,
    pinned_agent=None,
    expected_base_sha=None,
    settings=None,
):
    from .agents import requested_runtime, resolve_agent, routing_context

    # Lock the project to serialize assignment/dependency changes on MySQL.
    db.execute(select(Project).where(Project.id == project_id).with_for_update()).scalar_one()
    task = get_task(db, project_id, task_id)
    previous = db.scalar(select(Attempt).where(Attempt.task_id == task_id, Attempt.idempotency_key == key))
    if previous:
        if expected_base_sha and previous.base_sha != expected_base_sha:
            raise Rejected("This request key belongs to another preview")
        if run_id is None and bool(independent_qa) != previous.independent_qa:
            raise Rejected("Idempotency key already used with a different verification mode")
        if requested_runtime(previous) != runtime or previous.run_id != run_id:
            raise Rejected("Idempotency key already used for a different runtime")
        if previous.request_version not in (None, version) or previous.requested_by not in (None, actor):
            raise Rejected("Idempotency key already used by another actor or task revision")
        return previous
    if task.plan_id:
        from .plans import ensure_assignment

        ensure_assignment(db, task, run_id, from_plan)
    if not (repair or flow) and runtime == "codex" and run_id is None and worker_harness(db)[1] is not True:
        raise Rejected("Cannot confirm Codex on the worker. Check installation, login and runner heartbeat")
    ensure_unclaimed(db, task)
    if task.version != version or task.status not in ("backlog", "ready", "failed", "cancelled"):
        raise Rejected("Task changed or already has an active/delivered attempt; refresh first")
    if db.scalar(select(Attempt.id).where(Attempt.task_id == task_id, Attempt.runtime == "sync").limit(1)):
        raise Rejected("Request a new source sync with the latest revisions")
    if not task.criteria.strip():
        raise Rejected("Acceptance criteria required")
    project = get_project(db, project_id)
    if runtime == "agensh" and run_id is None:
        raise Rejected("Agensh ACP dispatch requires a Project Run")
    run = None
    # Only the checkpoint command constructs this internal flow. The public
    # dispatch envelope cannot substitute checks for a run's required agent.
    checkpoint = runtime == "checks" and (flow or {}).get("kind") == "checkpoint"
    if run_id:
        from .runs import scoped_run

        run = scoped_run(db, project_id, run_id, lock=True)
        refreshing = (
            from_plan and task.plan_id and task.plan_step and runtime == "checks" and run.delivery == "local"
        )
        if run.runtime != runtime and runtime != "sync" and not refreshing and not checkpoint:
            raise Rejected("Dispatch runtime must match the immutable run configuration")
        if run.state in ("stopped", "stopping", "failed", "blocked") or run.desired_state == "stopped":
            raise Rejected("Run is not accepting work")
    if project.require_pr and (not run or run.delivery not in PR_DELIVERIES):
        raise Rejected("Project policy requires a PR run")
    if run and run.delivery == "github":
        from .github_forge import enabled

        enabled(project, run)
    if run and run.delivery in PR_DELIVERIES and runtime == "checks" and not checkpoint:
        raise Rejected("A PR requires a worker change or a source sync")

    from .budget import Budgets, allocation

    if pinned_agent:
        role, profile = pinned_agent
    else:
        context = routing_context(db, project_id) if runtime not in ("sync", "checks") else None
        role, profile = resolve_agent(context, task.agent, run, runtime, planning=task.plan_step == 0)
    if agent_revision and (not profile or profile["revision"] != agent_revision):
        raise Rejected("Agent assignment changed. Refresh the task before dispatch")
    if profile:
        runtime = profile["runtime"]
    if checkpoint:
        if run and independent_qa != (run.workflow != "manual"):
            raise Rejected("The checkpoint would change the verification workflow")
    elif run:
        if independent_qa and run.workflow == "manual":
            raise Rejected("Choose the verification mode when creating a run")
        independent_qa = (
            run.workflow != "manual" and runtime not in ("checks", "sync") and task.plan_step != 0
        )
    elif independent_qa and runtime != "codex":
        raise Rejected("Direct verification requires Codex")
    if (
        task.status in ("failed", "cancelled")
        and not (repair or flow)
        and (not independent_qa or (run and run.workflow == "adaptive"))
    ):
        from .verification import pending_tester_commit

        latest = db.scalar(
            select(Attempt)
            .where(Attempt.project_id == project_id, Attempt.task_id == task_id)
            .order_by(Attempt.created_at.desc(), Attempt.id.desc())
            .limit(1)
        )
        if latest and (not independent_qa or latest.run_id != run_id) and pending_tester_commit(latest):
            raise Rejected("Restarting this task requires mandatory independent verification")
    if independent_qa and (flow or {}).get("kind") not in ("qa", "checkpoint"):
        # Fail before spending on an author if verification is already impossible.
        resolve_agent(
            routing_context(db, project_id),
            {"role": "tester"},
            run,
            profile["requested_runtime"],
            verifying=True,
        )
    # A pinned continuation can wait in the normal queue during a budget hold.
    # Admission still reserves tokens and applies all runtime and capacity gates.
    if not (repair or flow):
        Budgets(db).ensure_open(allocation(db, project_id), run, runtime)
    if not project.checks:
        raise Rejected("Configure acceptance commands before dispatch")
    from . import staging

    if staging.integrated(run, task):
        if runtime in ("sync", "checks") and not checkpoint:
            raise Rejected("Plan integration needs an agent and independent verification")
        if not (repair or flow):
            flow = staging.assignment(db, task, run)
    for dependency in task.dependencies:
        required = get_task(db, project_id, dependency)
        if staging.depends_on(required, task, run):
            continue
        if required.status != "done" or not required.accepted_attempt_id:
            raise Rejected("Dependency is not accepted yet")
    changed = db.execute(
        update(Task)
        .where(Task.id == task_id, Task.version == version, Task.status == task.status)
        .values(status="assigned", version=version + 1, updated_at=time.time())
    )
    if changed.rowcount != 1:
        raise Rejected("Concurrent assignment; refresh task")
    attempt = Attempt(
        project_id=project_id,
        run_id=run_id,
        task_id=task_id,
        runtime=runtime,
        agent_role=role,
        agent_profile=profile,
        repair=repair,
        flow=flow,
        independent_qa=independent_qa,
        idempotency_key=key,
        requested_by=actor,
        request_version=version,
    )
    if expected_base_sha:
        from .readiness import confirm_base

        attempt.base_sha = confirm_base(settings, project, expected_base_sha)
    db.add(attempt)
    db.flush()
    audit(
        db,
        project_id,
        "attempt.queued",
        actor,
        {
            "task_id": task_id,
            "runtime": runtime,
            "agent_role": role,
            "model": profile.get("model") if profile else None,
            "run_id": run_id,
            "version": version,
            "command_id": attempt.id,
        },
        attempt.id,
    )
    return attempt


def edit_task(db, project_id, task_id, version, values, actor):
    db.execute(select(Project).where(Project.id == project_id).with_for_update()).scalar_one()
    task = get_task(db, project_id, task_id)
    if task.plan_id:
        raise Rejected("This task belongs to a work plan. Review the proposal before approving it")
    if task.status not in ("backlog", "ready", "failed", "cancelled"):
        raise Rejected("Cannot edit criteria while an attempt is active or delivered")
    if "dependencies" in values:
        values["dependencies"] = dependencies(db, project_id, values["dependencies"], task_id)
    values.update(version=version + 1, updated_at=time.time())
    changed = db.execute(update(Task).where(Task.id == task_id, Task.version == version).values(**values))
    if changed.rowcount != 1:
        raise Rejected("Task revision changed; refresh before editing")
    audit(db, project_id, "task.updated", actor, {"task_id": task_id})


def control(db):
    row = db.get(Control, 1)
    if row is None:
        row = Control(id=1, paused=False, token_limit=0)
        db.add(row)
        db.flush()
    return row
