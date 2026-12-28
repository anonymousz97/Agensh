"""A private Git pin is a handoff to fresh checks, never a delivery receipt."""

import hashlib
import json
import subprocess
import time

from sqlalchemy import select

from . import repairs
from .acp_dispatch import read_file
from .assignment import identity, validate
from .db import write
from .domain import Rejected, audit
from .git_read import SHA, read
from .gitops import GitError, git, mirror_path, resolve
from .models import Attempt, Delivery, Event, SessionTrace, Task, WorkPlan
from .recovery import stopped
from .worktrees import observe

PUBLIC_FIELDS = ("generation", "base_sha", "head_sha", "created_at", "total", "delivery")


def resumed(row):
    return (row.flow or {}).get("kind") == "checkpoint"


def ref(source_id):
    return "refs/factory/checkpoints/" + source_id


def policy(db, project, task, run, row, *, reviewing=None):
    """Compare the immutable assignment, task and check policy without exposing private argv."""
    fields = [
        row.id,
        row.project_id,
        row.task_id,
        row.run_id,
        row.request_version,
        row.requested_by,
        row.generation,
        row.runtime,
        row.native_session,
        row.agent_role,
        row.agent_profile,
        row.independent_qa,
        row.base_sha,
        row.branch,
        row.flow,
        task.title,
        task.description,
        task.criteria,
        task.priority,
        task.agent,
        task.dependencies,
        task.plan_id,
        task.plan_step,
        task.plan_dialogue if reviewing is None else original_dialogue(db, task, row, reviewing),
        project.base_branch,
        project.require_pr,
        project.setup,
        project.checks,
        (run or project).affected_ci,
        (run or project).require_product_acceptance,
    ]
    if run:
        fields.extend([run.runtime, run.delivery, run.workflow, run.setup, run.checks, run.github_config])
    if task.plan_id:
        plan = db.get(WorkPlan, task.plan_id)
        if not plan:
            raise Rejected("The approved plan is missing")
        fields.extend([plan.proposal_id, plan.approved_by, plan.goal, plan.summary, plan.steps])
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def complete(db, row):
    trace = db.get(SessionTrace, row.id)
    return bool(
        row.runtime in repairs.AGENTS
        and row.native_session
        and row.received_at
        and not row.telemetry_error
        and trace
        and trace.generation == row.generation
        and trace.closed_at
        and trace.active_turn is None
        and trace.stop_reason == "completed"
    )


def evidence(directory, row):
    # Completion was already confirmed by the runtime adapter. Bind future reuse
    # to the exact receipt (ACP) or final CLI output observed at that boundary.
    if row.runtime == "agensh":
        raw = read_file(directory / "acp" / "receipt.json", 256 * 1024)
    else:
        raw = read_file(directory / "agent.log", 20 * 1024 * 1024)
    return hashlib.sha256(raw).hexdigest()


def save(db, settings, project, task, run, row, path, head):
    """Called under the live lease after completion, clarification handling and commit."""
    from .staging import integrated

    if (
        row.runtime not in repairs.AGENTS
        or row.cancel_requested
        or row.repair
        or (row.flow and row.flow.get("kind") != "stage")
        or (task.plan_id and not integrated(run, task))
        or (row.agent_profile or {}).get("permissions") != "workspace-write"
        or (run and run.delivery not in ("local", "github"))
        or head == row.base_sha
        or not complete(db, row)
    ):
        return False
    observation = row.checkout or {}
    if (
        observation.get("state") != "observed"
        or observation.get("sha") != head
        or observation.get("branch") != "factory/" + row.id
        or row.workspace != str(path)
    ):
        return False
    mirror = mirror_path(settings, project)
    try:
        validate(identity(row))
        if (
            git(path, "status", "--porcelain", "--untracked-files=all")
            or git(path, "merge-base", row.base_sha, head) != row.base_sha
            or resolve(mirror, "refs/heads/" + project.base_branch) != row.base_sha
        ):
            return False
        digest = evidence(path.parent, row)
        # No checkout, remote, tracking branch or FETCH_HEAD. Empty old value
        # makes creation exclusive even after an uncertain transaction result.
        git(
            mirror,
            "fetch",
            "--no-tags",
            "--no-recurse-submodules",
            "--no-write-fetch-head",
            "--",
            str(path),
            head,
            timeout=60,
        )
        git(mirror, "update-ref", ref(row.id), head, "")
    except (OSError, ValueError, subprocess.SubprocessError):
        audit(db, project.id, "checkpoint.skipped", "runner", {"generation": row.generation}, row.id)
        return False
    public = dict(
        generation=row.generation,
        base_sha=row.base_sha,
        head_sha=head,
        delivery=run.delivery if run else "local",
        total=len(run.checks if run else project.checks),
        created_at=time.time(),
    )
    row.worker_checkpoint = dict(
        **public,
        slot=row.slot,
        policy=policy(db, project, task, run, row),
        dialogue_size=len(task.plan_dialogue) if task.plan_dialogue is not None else None,
        digest=digest,
        completed=[],
    )
    audit(db, project.id, "checkpoint.saved", "runner", {**public, "run_id": row.run_id}, row.id)
    return True


def progress(runner, row, index, code):
    with write(runner.sessions) as db:
        active, _ = runner.assignment(db, row.id, row.generation)
        data = active.worker_checkpoint
        if data and data["generation"] == row.generation:
            active.worker_checkpoint = {
                **data,
                "completed": [*data["completed"], {"index": index, "exit_code": code}],
            }


def recorded(db, source):
    """Do not infer authority from an incomplete JSON row or a private ref alone."""
    data = source.worker_checkpoint
    if (
        not isinstance(data, dict)
        or not all(key in data for key in (*PUBLIC_FIELDS, "policy", "slot", "digest"))
        or not isinstance(data.get("completed"), list)
        or data["generation"] != source.generation
        or data["base_sha"] != source.base_sha
        or not isinstance(data["head_sha"], str)
        or not SHA.fullmatch(data["head_sha"])
    ):
        raise Rejected("Incomplete checkpoint record")
    saved = db.scalar(
        select(Event).where(
            Event.attempt_id == source.id,
            Event.project_id == source.project_id,
            Event.kind == "checkpoint.saved",
            Event.actor == "runner",
        )
    )
    public = {key: data[key] for key in PUBLIC_FIELDS}
    if not saved or saved.detail != {**public, "run_id": source.run_id}:
        raise Rejected("Missing checkpoint audit")
    return public


def link(source):
    data = source.worker_checkpoint
    return dict(
        kind="checkpoint",
        source_id=source.id,
        generation=data["generation"],
        base_sha=data["base_sha"],
        head_sha=data["head_sha"],
    )


def inputs(source):
    flow = source.flow
    if not flow or flow.get("kind") != "stage":
        return []
    return [
        {k: point[k] for k in ("source_id", "head_sha", "base_sha")}
        for point in (flow, *flow.get("incoming", []))
    ]


def plan_inputs(db, settings, project, task, run, source, *, at_review=False):
    """Only reuse the approved parent set. Never reconstruct an interrupted merge."""
    from . import staging
    from .integration_repair import validate

    if not task.plan_id:
        if source.flow:
            raise Rejected("Unexpected checkpoint inputs")
        return
    if not staging.integrated(run, task) or not source.independent_qa:
        raise Rejected("Only independently verified plan steps may resume")
    plan = staging.active_plan(db, task, run)
    staging.proposal_base(db, plan, source.base_sha)
    parents = staging.parents(db, task, run)
    repo = mirror_path(settings, project)
    if (
        inputs(source) != [repairs.pin(parent) for parent in parents]
        or any(parent.base_sha != source.base_sha for parent in parents)
        or not staging.contains(
            repo,
            source.worker_checkpoint["head_sha"],
            [source.base_sha, *(parent.head_sha for parent in parents)],
        )
    ):
        raise Rejected("The approved checkpoint inputs changed")
    validate(db, settings, project, task, run, source, current=not at_review)
    # Final plan review already walks the whole DAG. Validate immediate
    # parents on resume without recursively walking all paths during review.
    if not at_review:
        for parent in parents:
            staging.verified(db, settings, repo, project, db.get(Task, parent.task_id), run, parent)


def author(db, child):
    """Recover the original native session even when the new attempt has no model."""
    source = db.get(Attempt, child.flow.get("source_id")) if child.flow.get("source_id") else None
    if not source:
        raise Rejected("Missing checkpoint author")
    recorded(db, source)
    origin = db.get(Attempt, (child.recovery or {}).get("origin_id", child.id))
    event = db.scalar(
        select(Event).where(
            Event.project_id == child.project_id,
            Event.attempt_id == source.worker_checkpoint.get("first_id"),
            Event.kind == "checkpoint.resumed",
            Event.actor == child.requested_by,
        )
    )
    if (
        not event
        or not origin
        or origin.id != event.attempt_id
        or event.detail
        != dict(task_id=child.task_id, run_id=child.run_id, version=origin.request_version, **child.flow)
        or source.worker_checkpoint.get("next_id") != child.id
        or source.status not in ("failed", "cancelled")
        or source.generation != child.flow.get("generation")
        or source.task_id != child.task_id
        or source.project_id != child.project_id
        or source.run_id != child.run_id
        or source.independent_qa != child.independent_qa
        or source.base_sha != child.base_sha
        or child.head_sha not in (None, child.flow.get("head_sha"))
        or child.runtime != "checks"
        or child.flow != link(source)
        or not complete(db, source)
    ):
        raise Rejected("Checkpoint author or assignment changed")
    return source


def pinned(settings, project, data, *, applied_sha=None):
    mirror = mirror_path(settings, project)
    try:
        if (
            resolve(mirror, "refs/heads/" + project.base_branch) == (applied_sha or data["base_sha"])
            and resolve(mirror, ref(data["source_id"])) == data["head_sha"]
            and git(mirror, "merge-base", data["base_sha"], data["head_sha"]) == data["base_sha"]
        ):
            return
    except (OSError, GitError, subprocess.SubprocessError):
        pass
    raise Rejected("Checkpoint or project base changed")


def answer_digest(child, question, followup, message):
    fields = [
        child.id,
        child.generation,
        question.id,
        question.generation,
        question.native_session,
        question.request_version,
        question.agent_profile,
        question.flow,
        followup.id,
        message,
    ]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def bind_answer(db, task, question, followup):
    """Keep an ordered, private receipt in the transaction that queued the next Tester."""
    child = db.get(Attempt, question.flow["source_id"])
    if not child or not resumed(child):
        return
    source = author(db, child)
    data = source.worker_checkpoint
    digest = answer_digest(child, question, followup, task.plan_dialogue[-1])
    source.worker_checkpoint = {**data, "qa_answers": [*data.get("qa_answers", []), digest]}


def original_dialogue(db, task, source, child):
    """Exclude only proven post-resume Tester exchanges from the original assignment hash."""
    proofs = source.worker_checkpoint.get("qa_answers", [])
    if proofs == []:
        return task.plan_dialogue
    history = task.plan_dialogue
    size = source.worker_checkpoint.get("dialogue_size")
    if (
        not child.independent_qa
        or not isinstance(history, list)
        or not isinstance(proofs, list)
        or (size is not None and (type(size) is not int or size < 0))
        or len(history) != (size or 0) + len(proofs)
    ):
        raise Rejected("Missing checkpoint Tester dialogue")
    scope = "plan" if task.plan_id else "task"
    for message, digest in zip(history[size or 0 :], proofs, strict=True):
        if (
            not isinstance(message, dict)
            or not message.get("answer")
            or not isinstance(message.get("attempt_id"), str)
        ):
            raise Rejected("Incomplete checkpoint Tester answer")
        question = db.get(Attempt, message["attempt_id"])
        key = ("reverify:" if message.get("reverify") else "answer:") + message["attempt_id"]
        followup = db.scalar(
            select(Attempt).where(Attempt.task_id == task.id, Attempt.idempotency_key == key)
        )
        for turn in (question, followup):
            if (
                not turn
                or turn.project_id != child.project_id
                or turn.task_id != child.task_id
                or turn.run_id != child.run_id
                or not turn.independent_qa
                or turn.agent_role != "tester"
                or (turn.agent_profile or {}).get("permissions") != "read-only"
                or (turn.flow or {}).get("kind") != "qa"
                or any(turn.flow.get(k) != v for k, v in repairs.pin(child).items())
            ):
                raise Rejected("Mismatched checkpoint Tester assignment")
        detail = dict(task_id=task.id, run_id=child.run_id, previous_id=question.id)
        if task.plan_id:
            detail["plan_id"] = task.plan_id
        asked = db.scalar(
            select(Event.detail).where(
                Event.project_id == child.project_id,
                Event.attempt_id == question.id,
                Event.kind == scope + ".question",
                Event.actor == "runner",
            )
        )
        answered = db.scalar(
            select(Event.detail).where(
                Event.project_id == child.project_id,
                Event.attempt_id == followup.id,
                Event.kind == scope + ".answered",
                Event.actor == followup.requested_by,
            )
        )
        if (
            asked != dict(task_id=task.id, plan_id=task.plan_id, run_id=child.run_id, base_sha=child.base_sha)
            or answered != detail
            or question.status != "question"
            or question.base_sha != child.base_sha
            or not complete(db, question)
            or question.native_session == source.native_session
            or question.request_version is None
            or followup.request_version != question.request_version + repairs.FINISHED_VERSION_DELTA
            or followup.requested_by != message.get("answered_by")
            or answer_digest(child, question, followup, message) != digest
        ):
            raise Rejected("Missing or changed checkpoint Tester answer")
    return history[:size] if size is not None else None


def review(db, settings, project, task, run, row, applied_sha):
    """Re-establish provenance at review, including GitHub merge reconciliation."""
    if resumed(row):
        source = author(db, row)
        if (
            row.head_sha != row.flow["head_sha"]
            or source.worker_checkpoint["policy"] != policy(db, project, task, run, source, reviewing=row)
            or (run and run.delivery == "github" and source.requested_by != row.requested_by)
        ):
            raise Rejected("The reviewed revision is no longer bound to the original assignment")
        pinned(settings, project, row.flow, applied_sha=applied_sha)
        plan_inputs(db, settings, project, task, run, source, at_review=True)


def archived_checkout(settings, project, source):
    """Inspect an old checkout read-only, using the mirror's trusted Git configuration."""
    data = source.worker_checkpoint
    directory = settings.data / "attempts" / source.id
    path = directory / "work"
    current = observe(settings, source.id, source.workspace)
    if (
        current.get("state") != "observed"
        or current.get("sha") != data["head_sha"]
        or current.get("branch") != source.branch
        or not (path / ".git" / "index").is_file()
        or (path / ".git" / "index").is_symlink()
    ):
        raise Rejected("Missing or changed checkpoint checkout")
    mirror = mirror_path(settings, project)

    def changed(*args):
        return read(
            mirror,
            "--work-tree=" + str(path),
            *args,
            limit=4096,
            env={"GIT_INDEX_FILE": str(path / ".git" / "index")},
        )

    diff = ("diff", "--no-ext-diff", "--no-textconv", "--name-only", "--ignore-submodules=none")
    if (
        changed(*diff, "--cached", data["head_sha"], "--")
        or changed(*diff, data["head_sha"], "--")
        or changed("ls-files", "--others", "--exclude-standard")
    ):
        raise Rejected("Checkpoint checkout is dirty. Inspect the original workspace")
    if (
        not stopped(directory, source, archived_slot=data["slot"])
        or evidence(directory, source) != data["digest"]
    ):
        raise Rejected("Checkpoint execution evidence changed")


def unpublished(db, settings, project, run, source):
    """Only an interrupted internal CI job may have a GitHub delivery record."""
    from .delivery import matches
    from .github_forge import enabled
    from .publication import mirror

    ticket = db.get(Delivery, source.id)
    private = mirror(settings, project, source)
    if run and run.delivery == "github":
        enabled(project, run)
    if not ticket and not source.head_sha and not private:
        return
    if (
        not run
        or run.delivery != "github"
        or not matches(ticket, source, run)
        or source.worker_checkpoint["head_sha"] != private
        or ticket.state != "blocked"
        or ticket.issue is not None
        or ticket.pull is not None
        or ticket.decision is not None
        or ticket.receipt is not None
        or ticket.locked_project
        or ticket.lease_id
        or ticket.lease_until is not None
        or ticket.next_sync_at is not None
        or ticket.external
        != dict(
            provider="github",
            **run.github_config["identity"],
            state="unpublished",
            required_checks=run.github_config["required_checks"],
        )
        or db.scalar(
            select(Event.id)
            .where(Event.project_id == project.id, Event.attempt_id == source.id, Event.kind.like("github.%"))
            .limit(1)
        )
    ):
        raise Rejected("A delivery may already exist. Reconcile before retry")


def verify_source(db, settings, project, task, run, source):
    recorded(db, source)
    data = source.worker_checkpoint
    if (
        not source.workspace
        or source.status not in ("failed", "cancelled")
        or source.slot is not None
        or source.lease_until is not None
        or not source.ended_at
        or source.checks
        or source.review
        or source.repair
        or (source.flow and source.flow.get("kind") != "stage")
        or source.branch != "factory/" + source.id
        or task.project_id != source.project_id
        or task.id != source.task_id
        or source.project_id != project.id
        or source.run_id != (run.id if run else None)
        or (run and (run.project_id != project.id or run.delivery not in ("local", "github")))
        or data.get("policy") != policy(db, project, task, run, source)
        or not complete(db, source)
    ):
        raise Rejected("Checkpoint assignment, policy or execution evidence changed")
    if not repairs.can_assign(db, settings, project.id, source.requested_by):
        raise Rejected("The original operator no longer has project access")
    unpublished(db, settings, project, run, source)
    try:
        pinned(settings, project, link(source))
        plan_inputs(db, settings, project, task, run, source)
        archived_checkout(settings, project, source)
    except Rejected:
        raise
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        raise Rejected("Cannot verify the checkpoint checkout and receipts") from None


def verify_child(db, settings, project, task, run, row):
    source = author(db, row)
    if (
        row.cancel_requested
        or row.repair
        or row.source_sha
        or not repairs.run_open(run)
        or not repairs.can_assign(db, settings, project.id, row.requested_by)
        or (run and run.delivery == "github" and row.requested_by != source.requested_by)
    ):
        raise Rejected("Cannot run checkpoint checks under this assignment")
    verify_source(db, settings, project, task, run, source)
    return source
