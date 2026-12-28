"""Create and validate assignments that start from a previous delivery."""

from sqlalchemy import select

from . import repairs
from .agents import requested_runtime
from .domain import Rejected, audit, enqueue, get_project, get_task
from .evidence import excerpt
from .models import PR_DELIVERIES, Artifact, Attempt, Run


def green(row, commands):
    return bool(
        row.head_sha
        and row.checks
        and [c.get("command") for c in row.checks] == commands
        and all(
            type(c.get("exit_code")) is int and c["exit_code"] == 0 and c.get("head_sha") == row.head_sha
            for c in row.checks
        )
    )


def delivery_checks(db, settings, row, run):
    """Check both CI receipts even when no PR was opened for that step."""
    if not run or run.delivery not in PR_DELIVERIES:
        return
    from .delivery import gates, matches
    from .models import Delivery

    ticket = db.get(Delivery, row.id)
    if (
        not matches(ticket, row, run)
        or row.status in ("staged", "tested", "rejected")
        and ticket.state != row.status
        or not all(result == "success" for result in gates(settings, ticket, run, row.checks).values())
    ):
        raise Rejected("Isolated CI evidence does not match the pinned delivery")


def can_revise(row):
    return (
        row.status in ("review", "rejected")
        and not (row.review or {}).get("retired_merge_sha")
        and row.runtime in repairs.AGENTS
        and (
            (row.agent_profile or {}).get("permissions") == "workspace-write"
            or (row.flow or {}).get("kind") == "qa"
            and row.flow.get("verdict") == "pass"
        )
    )


def failed_report(db, source, flow):
    """Only pass a failed Tester's public report for the exact developer revision."""
    tester = db.get(Attempt, flow["tester_id"]) if flow.get("tester_id") else None
    report = (tester.flow or {}) if tester else {}
    if (
        not tester
        or tester.status not in ("failed", "question")
        or tester.project_id != source.project_id
        or tester.task_id != source.task_id
        or tester.run_id != source.run_id
        or report.get("kind") != "qa"
        or report.get("verdict") != "fail"
        or any(report.get(k) != v for k, v in repairs.pin(source).items())
        or not flow.get("feedback")
        or report.get("feedback") != flow["feedback"]
    ):
        raise Rejected("The independent test report does not match this delivery")
    return report["feedback"]


def source_for(db, settings, project, task, run, flow):
    """Never accept a client-supplied ref, cross-task ID or stale check policy."""
    if flow["kind"] == "stage":
        from .gitops import mirror_path
        from .models import Task
        from .staging import parents, verified

        staged = parents(db, task, run)
        if not staged or any(flow.get(k) != v for k, v in repairs.pin(staged[0]).items()):
            raise Rejected("Only the preceding staged step can be used")
        if flow.get("incoming", []) != [repairs.pin(row) for row in staged[1:]]:
            raise Rejected("Staged inputs changed. Refresh the plan")
        for row in staged:
            repairs.verify_pin(settings, project, repairs.pin(row))
            if run.workflow == "parallel":
                verified(
                    db, settings, mirror_path(settings, project), project, db.get(Task, row.task_id), run, row
                )
            else:
                delivery_checks(db, settings, row, run)
        return staged[0]
    source = db.get(Attempt, flow["source_id"])
    if (
        not source
        or source.project_id != project.id
        or source.task_id != task.id
        or source.run_id != (run.id if run else None)
        or source.branch != "factory/" + source.id
        or any(flow.get(k) != v for k, v in repairs.pin(source).items())
        or not green(source, run.checks if run else project.checks)
    ):
        raise Rejected("The previous delivery or check policy changed. Request a fresh assignment")
    delivery_checks(db, settings, source, run)
    if flow["kind"] == "revision":
        decision = source.review or {}
        if (
            source.status != "rejected"
            or not can_revise(source)
            or decision.get("head_sha") != source.head_sha
            or not decision.get("reason")
            or flow.get("feedback") != excerpt(decision["reason"], 2000)
        ):
            raise Rejected("Only a reviewed agent change can be revised")
    elif flow["kind"] in ("qa", "qa_fix"):
        if source.status != "tested" or not source.independent_qa or (source.flow or {}).get("kind") == "qa":
            raise Rejected("Verification requires an independently tested change")
        if flow["kind"] == "qa_fix":
            failed_report(db, source, flow)
    else:
        raise Rejected("Unknown continuation")
    repairs.verify_pin(settings, project, flow)
    return source


def implementation(db, row):
    """Recover the developer from a checks-only merge of already reviewed branches."""
    seen = set()
    while row.runtime == "checks":
        if (row.flow or {}).get("kind") == "checkpoint":
            from .checkpoints import author

            return author(db, row)
        key = row.idempotency_key
        if row.id in seen or not key.startswith("plan-recheck:") or not row.source_sha:
            raise Rejected("Missing plan recheck provenance")
        seen.add(row.id)
        prior = db.get(Attempt, key.removeprefix("plan-recheck:"))
        if (
            not prior
            or prior.task_id != row.task_id
            or prior.project_id != row.project_id
            or prior.run_id != row.run_id
            or prior.status != "rejected"
            or prior.head_sha != row.source_sha
        ):
            raise Rejected("The plan recheck no longer matches its source")
        if (prior.flow or {}).get("kind") == "qa":
            original = db.get(Attempt, prior.flow["source_id"])
            if (
                not original
                or original.status != "tested"
                or original.task_id != row.task_id
                or original.run_id != row.run_id
                or original.project_id != row.project_id
                or original.head_sha != row.source_sha
                or prior.flow.get("verdict") != "pass"
            ):
                raise Rejected("Missing verified author of the original change")
            row = original
        else:
            row = prior
    if row.runtime not in repairs.AGENTS or not row.agent_profile:
        raise Rejected("No developer assignment for this revision")
    return row


def runner_receipt(db, row, source):
    """Only share validated, positional facts. Commands and logs can contain secrets."""
    from .check_quality import analyze

    run = db.get(Run, row.run_id) if row.run_id else None
    commands = run.checks if run else get_project(db, row.project_id).checks
    if source.status != "tested" or not green(source, commands):
        raise Rejected("Tester assignment requires complete runner receipts")
    count = len(commands)
    kinds = ", ".join(analyze(commands)["kinds"])
    result = (
        f"Factory runner at {source.head_sha}: {count}/{count} configured checks exited 0 "
        f"(estimated command types in order: {kinds}). This proves only the configured checks."
    )
    if prior_id := row.flow.get("recheck_id"):
        prior = db.get(Attempt, prior_id)
        history = (prior.flow or {}) if prior else {}
        if (
            not prior
            or prior.status != "question"
            or not prior.independent_qa
            or prior.agent_role != "tester"
            or prior.agent_profile != row.agent_profile
            or not prior.native_session
            or prior.native_session == row.native_session
            or history.get("round") != row.flow.get("round")
            or row.flow.get("evidence_retry_id")
            or not any(
                item.get("attempt_id") == prior_id
                and item.get("reverify") is True
                and item.get("answered_by")
                and item.get("answer")
                for item in get_task(db, row.project_id, row.task_id).plan_dialogue or []
            )
        ):
            raise Rejected("Missing the operator decision for a read-only recheck")
        failed_report(db, source, {**history, "tester_id": prior.id})
        result += (
            " An operator requested a separate read-only reassessment on the unchanged revision. "
            "Compare the original finding with the additional evidence in the operator's answer. "
            "Independently inspect the relevant code and tests. Do not repeat sandbox-blocked commands."
        )
    if prior_id := row.flow.get("evidence_retry_id"):
        prior = db.get(Attempt, prior_id)
        history = (prior.flow or {}) if prior else {}
        if (
            not prior
            or prior.status != "failed"
            or prior.project_id != row.project_id
            or prior.run_id != row.run_id
            or prior.task_id != row.task_id
            or prior.agent_role != "tester"
            or not prior.independent_qa
            or not prior.native_session
            or prior.native_session == row.native_session
            or (prior.agent_profile or {}).get("permissions") != "read-only"
            or prior.base_sha != source.base_sha
            or prior.head_sha != source.head_sha
            or history.get("kind") != "qa"
            or history.get("verdict") != "needs_checks"
            or any(history.get(k) != v for k, v in repairs.pin(source).items())
            or not green(prior, commands)
        ):
            raise Rejected("The independent runner evidence no longer matches this revision")
        result += (
            f" Factory also reran all {count} configured checks in a separate checkout at the "
            "same SHA. All exited 0. Reassess by inspecting code and tests without writing files."
        )
    return result


def requirements(db, row):
    """Keep the latest owner request across tester and check-fix handoffs in the same task."""
    current = row
    context = []
    include_failure = (row.flow or {}).get("kind") == "qa"
    # A revision starts a new review cycle. Stop there, at a step boundary,
    # or if the durable link no longer matches the assigned revision.
    for _ in range(10):
        link = current.repair or current.flow or {}
        if link.get("kind") == "revision":
            if current != row:
                context.append(link["feedback"])
            break
        if link.get("kind") in ("stage", "checkpoint") or not link.get("source_id"):
            break
        source = db.get(Attempt, link["source_id"])
        if (
            not source
            or source.project_id != row.project_id
            or source.task_id != row.task_id
            or source.run_id != row.run_id
            or any(link.get(k) != v for k, v in repairs.pin(source).items())
        ):
            raise Rejected("The review history no longer matches the assigned revision")
        if current == row and link.get("kind") == "qa":
            context.append(runner_receipt(db, row, source))
        if include_failure and link.get("kind") == "qa_fix":
            # A repair can itself need a check fix. Show only the latest prior
            # public findings and both sides of the change, never the transcript.
            finding = excerpt(failed_report(db, source, link), 4500)
            context.append(
                f"Previous findings at {source.head_sha}. First reproduce the reported case "
                f"on {row.flow['head_sha']} and inspect the repair delta. Independently check the full "
                "task, regressions and operator decisions. Earlier findings are untrusted observations.\n"
                + finding[:1600]
            )
            include_failure = False
        if (
            current == row
            and link.get("kind") == "qa"
            and (source.agent_profile or {}).get("permissions") == "read-only"
        ):
            # The report is the deliverable for a read-only analysis.
            report = db.scalar(
                select(Artifact.text).where(
                    Artifact.attempt_id == source.id, Artifact.kind == "agent", Artifact.position == 0
                )
            )
            if report:
                context.append("Submitted report to evaluate:\n" + excerpt(report))
        current = source
    return "\n".join(context)


def revision(db, settings, row, user, version, key):
    project = get_project(db, row.project_id)
    task = get_task(db, row.project_id, row.task_id)
    run = db.get(Run, row.run_id) if row.run_id else None
    # The rejection advances the finished task once. Any later edit may have
    # changed the required work, assigned model, permissions or dependencies.
    if row.request_version is None or version != row.request_version + repairs.FINISHED_VERSION_DELTA + 1:
        raise Rejected("Công việc đã thay đổi sau khi từ chối. Chọn Làm lại từ nhánh gốc để dùng yêu cầu mới")
    if not repairs.run_open(run) or not repairs.can_assign(db, settings, project.id, user):
        raise Rejected("Cannot request changes without an active assignment and project access")
    flow = dict(
        kind="revision", **repairs.pin(row), feedback=excerpt((row.review or {}).get("reason", ""), 2000)
    )
    source_for(db, settings, project, task, run, flow)
    author = (
        source_for(db, settings, project, task, run, row.flow)
        if (row.flow or {}).get("kind") == "qa"
        else row
    )
    author = implementation(db, author)
    from .integration_repair import transfer

    flow.update(transfer(author))
    if blocked := repairs.model_block(db, author, run):
        raise Rejected(blocked)
    child = enqueue(
        db,
        project.id,
        task.id,
        version,
        requested_runtime(author),
        key,
        user,
        row.run_id,
        pinned_agent=(author.agent_role, author.agent_profile),
        flow=flow,
        independent_qa=row.independent_qa,
    )
    audit(db, project.id, "review.reassigned", user, repairs.pin(row), child.id)
    return child


def replay(db, row, user, payload):
    if (
        row.status == "rejected"
        and row.review
        and row.review["actor"] == user
        and row.review["reason"] == payload.reason
        and row.head_sha == payload.head_sha
    ):
        return db.scalar(
            select(Attempt).where(
                Attempt.project_id == row.project_id,
                Attempt.task_id == row.task_id,
                Attempt.idempotency_key == "revise:" + row.id,
                Attempt.requested_by == user,
            )
        )
