"""A read-only final check can send defects back only to an approved contributing Developer."""

from . import staging
from .agents import resolve_agent, routing_context
from .continuations import failed_report, implementation, source_for
from .domain import Rejected
from .gitops import mirror_path
from .models import Attempt, Task

READERS = ("tester", "reviewer")


def reader_roles(context, run):
    if run.delivery != "local" or run.workflow not in staging.COMBINED:
        return []

    def permissions(role):
        try:
            _, profile = resolve_agent(context, {"role": role}, run, run.runtime)
            return (profile or {}).get("permissions")
        except Rejected:
            return None

    if permissions("developer") != "workspace-write":
        return []
    return [role for role in READERS if permissions(role) == "read-only"]


def eligible(run, steps):
    if (
        not run
        or run.delivery != "local"
        or run.workflow not in staging.COMBINED
        or len(steps) < 2
        or steps[-1].get("role") not in READERS
    ):
        return False
    dependencies = steps[-1]["depends_on"] if run.workflow == "parallel" else [len(steps) - 1]
    return any(steps[n - 1].get("role") == "developer" for n in dependencies)


def final_check(db, task, run):
    if not staging.integrated(run, task) or (task.agent or {}).get("role") not in READERS:
        return None
    plan = staging.active_plan(db, task, run)
    if (
        task.plan_step == len(plan.steps)
        and eligible(run, plan.steps)
        and task.agent["role"] == plan.steps[-1]["role"]
    ):
        return plan
    return None


def authorized(plan, task):
    return bool(
        plan
        and (
            plan.steps[-1].get("repair_integration") is True
            or any(
                m.get("repair_integration") is True and m.get("answered_by") and m.get("answer")
                for m in task.plan_dialogue or []
            )
        )
    )


def needs_grant(db, task, run, author):
    if not author or (author.agent_profile or {}).get("permissions") != "read-only":
        return False
    plan = final_check(db, task, run)
    return bool(plan and not authorized(plan, task))


def can_grant(run, plan, task, attempt):
    """Only offer a routing choice on the outstanding question for an eligible defect."""
    flow = (attempt.flow or {}) if attempt else {}
    return bool(
        attempt
        and attempt.status == "question"
        and not attempt.repair
        and task.plan_step == len(plan.steps)
        and eligible(run, plan.steps)
        and (task.agent or {}).get("role") == plan.steps[-1]["role"]
        and not authorized(plan, task)
        and (attempt.agent_profile or {}).get("permissions") == "read-only"
        and (flow.get("kind") == "qa_fix" or (flow.get("kind") == "qa" and flow.get("verdict") == "fail"))
    )


def transfer(source):
    receipt = source.repair or source.flow or {}
    if "writer_id" in receipt or "finding_id" in receipt:
        if not receipt.get("writer_id") or not receipt.get("finding_id"):
            raise Rejected("Incomplete evidence for a delegated integration fix")
        return dict(writer_id=receipt["writer_id"], finding_id=receipt["finding_id"])
    return {}


def writer(db, settings, project, task, run, finding_id, *, current=True):
    """Never take an agent choice, permissions or revision from model text."""
    plan = final_check(db, task, run)
    if not authorized(plan, task):
        raise Rejected("A contributing Developer must be authorized to repair the final integration")
    finding = db.get(Attempt, finding_id) if finding_id else None
    report = (finding.flow or {}) if finding else {}
    reader = db.get(Attempt, report["source_id"]) if report.get("source_id") else None
    if (
        not reader
        or reader.status != "tested"
        or reader.agent_role != task.agent["role"]
        or (reader.agent_profile or {}).get("permissions") != "read-only"
        or reader.project_id != project.id
        or reader.task_id != task.id
        or reader.run_id != run.id
        or not reader.native_session
        or finding.agent_role != "tester"
        or not finding.independent_qa
        or finding.base_sha != reader.base_sha
        or (finding.agent_profile or {}).get("permissions") != "read-only"
        or not finding.native_session
        or finding.native_session == reader.native_session
    ):
        raise Rejected("Missing independent integration defect report")
    failed_report(db, reader, dict(report, tester_id=finding.id))
    source_for(db, settings, project, task, run, report)
    repo = mirror_path(settings, project)
    parents = staging.parents(db, task, run)
    if not staging.contains(repo, reader.head_sha, [reader.base_sha, *(p.head_sha for p in parents)]):
        raise Rejected("The integration report does not include all approved inputs")
    for qa in parents:
        previous = db.get(Task, qa.task_id)
        if (previous.agent or {}).get("role") != "developer" or plan.steps[previous.plan_step - 1].get(
            "role"
        ) != "developer":
            continue
        staging.verified(db, settings, repo, project, previous, run, qa)
        candidate = implementation(db, db.get(Attempt, qa.flow["source_id"]))
        if (
            candidate.agent_role != "developer"
            or (candidate.agent_profile or {}).get("permissions") != "workspace-write"
        ):
            continue
        if current:
            _, profile = resolve_agent(routing_context(db, project.id), previous.agent, run, run.runtime)
            if profile != candidate.agent_profile:
                raise Rejected("The contributing Developer profile changed. Review the plan before repair")
        return candidate
    raise Rejected("No approved writable Developer on a verified input of this integration")


def route(db, settings, project, task, run, author, flow):
    if author.agent_profile["permissions"] == "read-only" and final_check(db, task, run):
        delegate = writer(db, settings, project, task, run, flow["tester_id"])
        flow.update(writer_id=delegate.id, finding_id=flow["tester_id"])
        return delegate
    flow.update(transfer(author))
    if "writer_id" in flow:
        validate(db, settings, project, task, run, author, current=True)
    return author


def validate(db, settings, project, task, run, author, *, current):
    receipt = transfer(author)
    if not receipt:
        if staging.integrated(run, task) and (task.agent or {}).get("role") not in (None, author.agent_role):
            raise Rejected("The submitted role does not match the approved plan")
        return
    delegate = writer(db, settings, project, task, run, receipt["finding_id"], current=current)
    if (
        delegate.id != receipt["writer_id"]
        or author.agent_role != delegate.agent_role
        or author.agent_profile != delegate.agent_profile
        or author.runtime != delegate.runtime
    ):
        raise Rejected("The submitted repair does not match the approved Developer")
