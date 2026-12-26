"""Fast-forward an integrated plan only after its owner reviews the combined tip."""

import time

from sqlalchemy import select

from .continuations import delivery_checks, green
from .domain import Rejected, audit, get_project
from .gitops import GitError, git, mirror_path, resolve
from .models import Attempt, Task, WorkPlan
from .repairs import pin


def integrated(run, task):
    return bool(run and run.workflow == "integrated" and task.plan_id and task.plan_step)


def proposal_base(db, plan, base):
    planner = db.get(Attempt, plan.proposal_id) if plan.proposal_id else None
    if (
        not planner
        or planner.project_id != plan.project_id
        or planner.run_id != plan.run_id
        or planner.status != "planned"
        or not base
        or planner.base_sha != base
    ):
        raise Rejected("The proposal was prepared against a different revision. Analyze the updated base")


def current_proposal(db, settings, plan):
    project = get_project(db, plan.project_id)
    try:
        base = resolve(mirror_path(settings, project), "refs/heads/" + project.base_branch)
    except (GitError, OSError):
        raise Rejected("Cannot verify the project base for this proposal") from None
    proposal_base(db, plan, base)


def earlier(db, task, run):
    """Pin the nearest staged tip even if the approved graph has independent steps."""
    if not integrated(run, task) or task.plan_step == 1:
        return None
    previous = db.scalar(
        select(Task).where(
            Task.project_id == task.project_id,
            Task.plan_id == task.plan_id,
            Task.plan_step == task.plan_step - 1,
        )
    )
    source = db.get(Attempt, previous.staged_attempt_id) if previous and previous.staged_attempt_id else None
    if (
        not source
        or previous.status != "staged"
        or source.status != "staged"
        or source.project_id != task.project_id
        or source.run_id != run.id
        or source.task_id != previous.id
        or source.branch != "factory/" + source.id
        or not green(source, run.checks)
        or (source.flow or {}).get("kind") != "qa"
        or source.flow.get("verdict") != "pass"
    ):
        raise Rejected("The preceding step must have a verified staged revision")
    return source


def depends_on(required, task, run):
    return bool(
        integrated(run, task)
        and required.status == "staged"
        and required.staged_attempt_id
        and required.plan_id == task.plan_id
        and 0 < required.plan_step < task.plan_step
    )


def active_plan(db, task, run):
    plan = db.get(WorkPlan, task.plan_id)
    if (
        not plan
        or plan.project_id != task.project_id
        or plan.run_id != run.id
        or plan.state != "running"
        or not plan.approved_by
        or not 1 <= task.plan_step <= len(plan.steps)
    ):
        raise Rejected("The integration plan is no longer approved or active")
    return plan


def stage(runner, db, project, run, task, row):
    plan = active_plan(db, task, run)
    prior = earlier(db, task, run)
    repo = mirror_path(runner.settings, project)
    if prior and (
        prior.base_sha != row.base_sha
        or git(repo, "merge-base", prior.head_sha, row.head_sha) != prior.head_sha
    ):
        raise Rejected("Candidate does not include the previous integration step")
    if task.plan_step == len(plan.steps):
        # Keep the real mirror untouched while the owner inspects the entire diff.
        runner.finish(db, row, "review")
    else:
        runner.finish(db, row, "staged")
        task.staged_attempt_id = row.id
        audit(
            db,
            project.id,
            "plan.staged",
            "runner",
            dict(plan_id=plan.id, step=task.plan_step, **pin(row)),
            row.id,
        )


def verified(db, settings, repo, project, task, run, qa):
    """Recheck both receipts and both immutable refs, including previously staged work."""
    flow = qa.flow or {}
    author = db.get(Attempt, flow["source_id"]) if flow.get("source_id") else None
    checks = run.checks if run else project.checks
    if (
        flow.get("kind") != "qa"
        or flow.get("verdict") != "pass"
        or not author
        or author.status != "tested"
        or qa.request_version is None
        or task.version != qa.request_version + 3
        or qa.agent_role != "tester"
        or (qa.agent_profile or {}).get("permissions") != "read-only"
        or not qa.native_session
        or qa.native_session == author.native_session
        or qa.head_sha != author.head_sha
        or qa.base_sha != author.base_sha
        or any(flow.get(k) != v for k, v in pin(author).items())
    ):
        raise Rejected("Independent verification is missing or mismatched")
    for row in (qa, author):
        delivery_checks(db, settings, row, run)
        if (
            row.project_id != project.id
            or row.task_id != task.id
            or row.run_id != (run.id if run else None)
            or not row.independent_qa
            or not green(row, checks)
            or row.branch != "factory/" + row.id
            or resolve(repo, "refs/heads/" + row.branch) != row.head_sha
        ):
            raise Rejected("Verified evidence or candidate revision changed before acceptance")


def review(db, settings, project, run, task, row):
    """Validate the whole chain before claiming approval or moving any branch."""
    if not row.independent_qa:
        if run and run.workflow == "adaptive" and low_risk(settings, project, task, row):
            return None
        if run and run.workflow != "manual" and row.runtime != "sync":
            raise Rejected("A verified run cannot bypass the tester")
        return None
    repo = mirror_path(settings, project)
    if resolve(repo, "refs/heads/" + project.base_branch) not in (row.base_sha, row.head_sha):
        raise Rejected("Branch changed during verification. Refresh the plan on the new base")
    verified(db, settings, repo, project, task, run, row)
    if not integrated(run, task):
        return None
    plan = active_plan(db, task, run)
    tasks = list(
        db.scalars(
            select(Task)
            .where(Task.project_id == project.id, Task.plan_id == plan.id, Task.plan_step > 0)
            .order_by(Task.plan_step)
            .with_for_update()
        )
    )
    if len(tasks) != len(plan.steps) or tasks[-1].id != task.id or task.plan_step != len(plan.steps):
        raise Rejected("Only the final step can be accepted")
    proposal_base(db, plan, row.base_sha)
    prior = row.base_sha
    chain = []
    for i, step in enumerate(tasks, 1):
        approved = plan.steps[i - 1]
        if (
            step.plan_step != i
            or step.accepted_attempt_id
            or any(getattr(step, k) != approved[k] for k in ("title", "criteria", "description"))
            or step.dependencies != [tasks[n - 1].id for n in approved["depends_on"]]
        ):
            raise Rejected("The integration steps no longer match the approved proposal")
        candidate = row
        if step.id != task.id:
            candidate = db.get(Attempt, step.staged_attempt_id) if step.staged_attempt_id else None
            if step.status != "staged" or not candidate or candidate.status != "staged":
                raise Rejected("Missing verified integration step")
            verified(db, settings, repo, project, step, run, candidate)
            chain.append((step, candidate))
        if candidate.base_sha != row.base_sha or git(repo, "merge-base", prior, candidate.head_sha) != prior:
            raise Rejected("A verified integration step is missing from the reviewed tip")
        prior = candidate.head_sha
    return plan, chain


def accept(db, integration, row):
    if not integration:
        return
    plan, chain = integration
    row.review = {**row.review, "integration_id": row.id}
    for task, attempt in chain:
        attempt.status = "accepted"
        attempt.review = {**row.review, "head_sha": attempt.head_sha}
        if row.review.get("pull"):
            from .models import Delivery

            ticket = db.get(Delivery, attempt.id)
            ticket.state = "included"
            ticket.receipt = dict(
                phase="included", integration_id=row.id, merge_sha=row.head_sha, pull=row.review["pull"]
            )
        task.status, task.accepted_attempt_id, task.staged_attempt_id = "done", attempt.id, None
        task.version += 1
        task.updated_at = time.time()
        audit(db, plan.project_id, "delivery.accepted", row.review["actor"], attempt.review, attempt.id)
    plan.state, plan.blocked_reason = "completed", None
    audit(
        db,
        plan.project_id,
        "plan.completed",
        row.review["actor"],
        dict(plan_id=plan.id, run_id=plan.run_id, integration_id=row.id),
        row.id,
    )


def low_risk(settings, project, task, row):
    """Narrow exception for adaptive runs. Classify the actual tree, not just the task label."""
    if task.priority in ("urgent", "high") or row.flow or row.repair:
        return False
    selection = task.agent or {}
    if selection.get("complexity") == "complex":
        return False
    if row.head_sha == row.base_sha:
        return (
            selection.get("kind") in ("review", "research")
            and (row.agent_profile or {}).get("permissions") == "read-only"
        )
    if selection.get("kind") != "docs":
        return False
    try:
        records = git(
            mirror_path(settings, project),
            "diff",
            "--raw",
            "--no-renames",
            "-z",
            row.base_sha,
            row.head_sha,
            "--",
        ).split("\0")
    except (GitError, UnicodeError):
        return False
    if not 3 <= len(records) <= 7 or len(records) % 2 != 1 or records[-1]:
        return False
    for header, path in zip(records[0:-1:2], records[1::2], strict=True):
        parts = header.split()
        if (
            len(parts) != 5
            or parts[0] not in (":100644", ":000000")
            or parts[1] != "100644"
            or parts[-1] not in ("A", "M")
        ):
            return False
        if path not in ("README.md", "CHANGELOG.md") and not (
            path.startswith("docs/")
            and path.endswith((".rst", ".md"))
            and all(not name.startswith(".") for name in path.split("/"))
            and path.split("/")[-1].lower() not in ("agents.md", "claude.md", "skill.md")
        ):
            return False
    return True
