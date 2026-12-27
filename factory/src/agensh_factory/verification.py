"""Independent read-only verification in a second leased, metered session."""

import json
import re
from contextlib import contextmanager
from typing import Annotated, Literal

from pydantic import Field
from sqlalchemy import select

from . import questions, repairs, staging
from .activity import activity
from .agents import Strict, requested_runtime, resolve_agent, routing_context
from .continuations import green, implementation, runner_receipt, source_for
from .domain import Rejected, audit, enqueue
from .models import Artifact, Attempt, Event, Project, Run, Task
from .plan_protocol import Question, Text, checked, unique


class Verdict(Strict):
    verdict: Literal["pass", "fail", "needs_checks"]
    summary: Text = Field(max_length=1000)
    evidence: list[Annotated[Text, Field(max_length=500)]] = Field(min_length=1, max_length=6)


def parse(text):
    text = (text or "").strip()
    if wrapped := re.fullmatch(r"\x60{3}(?:json)?\s*(\{.*\})\s*\x60{3}", text, re.I | re.S):
        text = wrapped[1]
    try:
        value = json.loads(text, object_pairs_hook=unique)
        if isinstance(value, dict) and "question" in value:
            result = Question.model_validate(value)
            checked(result.question)
            return result
        result = Verdict.model_validate(value)
        for line in [result.summary, *result.evidence]:
            checked(line)
        return result
    except (ValueError, RecursionError):
        return None


def is_tester(row):
    return (row.flow or {}).get("kind") == "qa"


def inspected(db, settings, row):
    # Evidence of an actual tool interaction only. It cannot replace trusted
    # checks or the owner's decision. Antigravity forbids shells in read-only mode.
    if row.runtime == "antigravity":
        from .antigravity_stream import READ

        details = db.scalars(
            select(Event.detail).where(
                Event.project_id == row.project_id,
                Event.attempt_id == row.id,
                Event.kind == "antigravity.tool.end",
                Event.actor == "antigravity",
            )
        )
        return any(
            d.get("generation") == row.generation and d.get("kind") in READ and d.get("status") == "completed"
            for d in details
        )
    return any(
        entry.kind == "terminal" and entry.status == "completed" and entry.exit_code == 0
        for entry in activity(settings.data, row)["items"]
    )


def schedule(db, settings, project, task, run, previous, agent, flow, actor, key):
    if not repairs.run_open(run) or not repairs.can_assign(db, settings, project.id, actor):
        raise Rejected("Run or project access prevents automatic verification")
    source_for(db, settings, project, task, run, flow)
    role, profile = agent
    task.status = "ready"
    db.flush()
    child = enqueue(
        db,
        project.id,
        task.id,
        task.version,
        profile["requested_runtime"],
        key,
        actor,
        previous.run_id,
        from_plan=bool(task.plan_id),
        pinned_agent=agent,
        independent_qa=True,
        flow=flow,
    )
    if blocked := repairs.model_block(db, child, run):
        raise Rejected(blocked)
    audit(
        db,
        project.id,
        "verification.queued",
        "runner",
        dict(
            previous_id=previous.id,
            role=role,
            round=flow["round"],
            assigned_by=actor,
            **{k: flow[k] for k in ("writer_id", "finding_id") if k in flow},
        ),
        child.id,
    )
    return child


@contextmanager
def automatic(db, row, task):
    """Persist the finished session even if a successor is refused during handoff."""
    try:
        with db.begin_nested():
            yield
    except Rejected as error:
        task.status = "failed"
        row.error = f"{row.error + '. ' if row.error else ''}Verification handoff blocked: {error}"
        audit(db, row.project_id, "verification.skipped", "runner", {"reason": str(error)}, row.id)


def fix(db, settings, row, actor, *, continued=False, key=None):
    from .integration_repair import route

    task, project = db.get(Task, row.task_id), db.get(Project, row.project_id)
    run = db.get(Run, row.run_id) if row.run_id else None
    source = source_for(db, settings, project, task, run, row.flow)
    author = implementation(db, source)
    number = row.flow["round"]
    if not continued and (number >= repairs.LIMIT or row.flow.get("continued")):
        raise Rejected("Automatic fix limit reached")
    flow = dict(
        kind="qa_fix",
        **repairs.pin(source),
        tester_id=row.id,
        feedback=row.flow["feedback"],
        round=number if continued else number + 1,
        continued=continued,
    )
    if row.flow.get("repeated_failure"):
        flow["repeated_failure"] = True
    author = route(db, settings, project, task, run, author, flow)
    return schedule(
        db,
        settings,
        project,
        task,
        run,
        row,
        (author.agent_role, author.agent_profile),
        flow,
        actor,
        key or "qa-fix:" + row.id,
    )


def recheck_only(db, settings, task, run, previous, actor):
    """Preserve the original failure and allow one operator-requested read-only assessment."""
    from .continuations import failed_report

    if not questions.can_reverify(previous):
        raise Rejected("Missing the original failed Tester question")
    project = db.get(Project, task.project_id)
    source = source_for(db, settings, project, task, run, previous.flow)
    failed_report(db, source, {**previous.flow, "tester_id": previous.id})
    flow = dict(
        kind="qa",
        **repairs.pin(source),
        round=previous.flow["round"],
        continued=bool(previous.flow.get("continued")),
        recheck_id=previous.id,
    )
    child = schedule(
        db,
        settings,
        project,
        task,
        run,
        previous,
        (previous.agent_role, previous.agent_profile),
        flow,
        actor,
        "reverify:" + previous.id,
    )
    audit(
        db,
        project.id,
        "verification.recheck",
        actor,
        dict(previous_id=previous.id, **repairs.pin(source)),
        child.id,
    )
    return child


def failed(runner, db, row, task, reason):
    from .integration_repair import needs_grant

    row.flow = {**row.flow, "verdict": "fail", "feedback": reason}
    row.error = "Independent verification found an issue"
    source = db.get(Attempt, row.flow["source_id"])
    if needs_grant(db, task, db.get(Run, row.run_id) if row.run_id else None, source):
        question = (
            "Bước kiểm tra cuối chỉ có quyền đọc. Bạn có cho phép Developer của nhánh đã qua kiểm thử "
            "sửa lỗi trên bản ghép và chuyển lại cho Tester không?\n" + reason[:1200]
        )
        runner.finish(db, row, questions.store(db, task, row, question))
        return
    if row.flow["round"] >= repairs.LIMIT or row.flow.get("recheck_id"):
        last = "lượt sửa theo chỉ dẫn" if row.flow.get("continued") else "hai lượt tự sửa"
        if row.flow.get("recheck_id"):
            last = "lượt kiểm tra lại"
        question = f"Tester vẫn phát hiện lỗi sau {last}. Bạn muốn agent xử lý thế nào?\n" + reason[:1300]
        runner.finish(db, row, questions.store(db, task, row, question))
        return
    runner.finish(db, row, "failed")
    with automatic(db, row, task):
        fix(db, runner.settings, row, row.requested_by)


def consume(runner, db, row):
    """A request for evidence may run trusted checks but can never grant a pass."""
    task, project = db.get(Task, row.task_id), db.get(Project, row.project_id)
    run = db.get(Run, row.run_id) if row.run_id else None
    source = source_for(db, runner.settings, project, task, run, row.flow)
    developer = implementation(db, source)
    if (
        row.agent_role != "tester"
        or row.agent_profile.get("permissions") != "read-only"
        or not row.native_session
        or not developer.native_session
        or row.native_session == developer.native_session
        or row.base_sha != source.base_sha
        or row.cancel_requested
        or runner.stopping.is_set()
    ):
        raise Rejected("Expected a new, independent, read-only tester session")
    if row.flow.get("evidence_retry_id") or row.flow.get("recheck_id"):
        runner_receipt(db, row, source)
    final = db.scalar(
        select(Artifact.text).where(
            Artifact.attempt_id == row.id, Artifact.kind == "agent", Artifact.position == 0
        )
    )
    report = parse(final)
    if isinstance(report, Question):
        runner.finish(db, row, questions.store(db, task, row, report.question))
        return True
    if not report or not inspected(db, runner.settings, row):
        row.error = "Missing independent tool observation or invalid verification report"
        if row.flow.get("format_retry") or row.flow.get("evidence_retry_id") or row.flow.get("recheck_id"):
            runner.finish(
                db,
                row,
                questions.store(
                    db,
                    task,
                    row,
                    "Tester chưa cung cấp đủ bằng chứng sau khi thử lại. Bạn có chỉ dẫn gì cho lượt kiểm tra tiếp theo?",
                ),
            )
        else:
            runner.finish(db, row, "failed")
            with automatic(db, row, task):
                schedule(
                    db,
                    runner.settings,
                    project,
                    task,
                    run,
                    row,
                    (row.agent_role, row.agent_profile),
                    {**row.flow, "format_retry": True},
                    row.requested_by,
                    "verify-format:" + row.id,
                )
        return True
    audit(
        db,
        project.id,
        "verification.report",
        "runner",
        dict(verdict=report.verdict, round=row.flow["round"], **repairs.pin(source)),
        row.id,
    )
    if report.verdict == "needs_checks":
        row.flow = {**row.flow, "verdict": "needs_checks"}
        # Local checks run under the runner, never under a writable tester. A Gitea
        # review already has isolated CI and must not open a PR without a pass.
        if (
            (run and run.delivery == "gitea")
            or row.flow.get("evidence_retry_id")
            or row.flow.get("format_retry")
            or row.flow.get("recheck_id")
        ):
            question = (
                "Tester chưa đủ bằng chứng để kết luận. Bạn muốn kiểm tra thêm điều gì?\n"
                + "\n".join([report.summary, *report.evidence])[:1300]
            )
            runner.finish(db, row, questions.store(db, task, row, question))
            return True
        return False
    if report.verdict == "fail":
        reason = "\n".join([report.summary, *report.evidence])
        prior = source.flow or {}
        if (
            prior.get("kind") == "qa_fix"
            and prior.get("feedback") == reason
            and source.head_sha != prior.get("head_sha")
        ):
            row.flow = {**row.flow, "repeated_failure": True}
            audit(
                db,
                row.project_id,
                "optimization.repeated_failure",
                "runner",
                {"status": "repeated_failure", "source": "tester"},
                row.id,
            )
        failed(runner, db, row, task, reason)
        return True
    row.flow = {**row.flow, "verdict": "pass"}
    return False


def assess(db, settings, row, project, task, run):
    if run and run.workflow == "adaptive" and row.independent_qa and not is_tester(row):
        row.independent_qa = not staging.low_risk(settings, project, task, row)
        audit(
            db,
            project.id,
            "verification.assessed",
            "runner",
            dict(independent_qa=row.independent_qa, task_id=task.id, head_sha=row.head_sha),
            row.id,
        )


def recheck_evidence(runner, db, row, project, task, run):
    """Permit one new read-only assessment on independently rerun local checks."""
    if (
        (run and run.delivery != "local")
        or row.flow.get("evidence_retry_id")
        or row.flow.get("recheck_id")
        or row.flow.get("format_retry")
        or row.agent_role != "tester"
        or (row.agent_profile or {}).get("permissions") != "read-only"
        or not row.independent_qa
        or not row.native_session
        or row.cancel_requested
        or runner.stopping.is_set()
    ):
        raise Rejected("Cannot retry verification on this evidence")
    row.error = "Tester requested runner evidence. The configured suite passed on the same revision"
    runner.finish(db, row, "failed")
    with automatic(db, row, task):
        flow = {k: v for k, v in row.flow.items() if k != "verdict"}
        child = schedule(
            db,
            runner.settings,
            project,
            task,
            run,
            row,
            (row.agent_role, row.agent_profile),
            {**flow, "evidence_retry_id": row.id},
            row.requested_by,
            "verify-evidence:" + row.id,
        )
        audit(
            db,
            project.id,
            "verification.evidence_retry",
            "runner",
            dict(previous_id=row.id, head_sha=row.head_sha, checks=len(row.checks)),
            child.id,
        )


def publish(runner, db, row, project, run):
    """Called after the exact revision was checked and pushed to its private ref."""
    task = db.get(Task, row.task_id)
    if not green(row, run.checks if run else project.checks):
        raise Rejected("The configured checks did not pass on this revision")
    if is_tester(row):
        source = source_for(db, runner.settings, project, task, run, row.flow)
        if source.head_sha != row.head_sha or source.base_sha != row.base_sha:
            raise Rejected("Tester did not verify this revision")
        if row.flow.get("verdict") == "needs_checks":
            return recheck_evidence(runner, db, row, project, task, run)
        if row.flow.get("verdict") != "pass":
            raise Rejected("Tester did not verify this revision")
        if staging.integrated(run, task):
            staging.stage(runner, db, project, run, task, row)
        else:
            runner.finish(db, row, "review")
        return
    if not run or run.delivery != "gitea":
        assess(db, runner.settings, row, project, task, run)
    if not row.independent_qa:
        runner.finish(db, row, "review")
        return
    runner.finish(db, row, "tested")
    with automatic(db, row, task):
        if runner.stopping.is_set() or row.cancel_requested:
            raise Rejected("Runner is stopping before independent verification")
        review(db, runner.settings, row, row.requested_by, "qa:" + row.id)


def review(db, settings, row, actor, key):
    project, task = db.get(Project, row.project_id), db.get(Task, row.task_id)
    run = db.get(Run, row.run_id) if row.run_id else None
    # An interrupted tester is never treated as the developer. Keep the exact author pin.
    source = source_for(db, settings, project, task, run, row.flow) if is_tester(row) else row
    author = implementation(db, source)
    agent = resolve_agent(
        routing_context(db, project.id), {"role": "tester"}, run, requested_runtime(author), verifying=True
    )
    previous = source.repair or source.flow or {}
    flow = dict(
        kind="qa",
        **repairs.pin(source),
        round=previous.get("round", 0),
        continued=bool(previous.get("continued")),
    )
    return schedule(db, settings, project, task, run, row, agent, flow, actor, key)


def pending_tester_commit(row):
    """Return the checked author commit when independent verification was interrupted."""
    if not row.independent_qa:
        return None
    if is_tester(row):
        if row.status in ("failed", "cancelled") and row.flow.get("verdict") != "fail":
            return row.flow.get("head_sha")
    elif row.status == "tested" and row.error:
        return row.head_sha
    return None


def record_tester_retry_version(row, version):
    """Pin the version reached by an additional Tester lifecycle transition."""
    if is_tester(row) and pending_tester_commit(row):
        row.flow = {**row.flow, "tester_retry_version": version}


def interrupted_fix(row):
    """A stopped receiver without a new delivery may reuse its confirmed input only."""
    if (
        row.status not in ("failed", "cancelled")
        or row.runtime not in repairs.AGENTS
        or row.head_sha
        or row.checks
        or not row.agent_profile
    ):
        return None
    if row.repair and not row.flow:
        return "repair"
    if row.independent_qa and (row.flow or {}).get("kind") == "qa_fix" and not row.repair:
        return "qa_fix"
    return None


def resume_fix(db, settings, row, user, key):
    """Manual replay keeps the exact agent, failed check/report and shared repair counter."""
    kind = interrupted_fix(row)
    plan = row.repair or row.flow or {}
    if not kind or plan.get("round") not in range(1, repairs.LIMIT + 1):
        raise Rejected("No interrupted fix for this revision")
    project, task = db.get(Project, row.project_id), db.get(Task, row.task_id)
    run = db.get(Run, row.run_id) if row.run_id else None
    if kind == "repair":
        repairs.prompt_context(db, settings, project, task, run, row)
        return repairs.followup(db, settings, project, task, run, row, user, plan, key=key)
    source = source_for(db, settings, project, task, run, plan)
    developer = implementation(db, source)
    if plan.get("writer_id"):
        from .integration_repair import validate

        validate(db, settings, project, task, run, row, current=True)
        developer = row
    if (developer.agent_role, developer.agent_profile) != (row.agent_role, row.agent_profile):
        raise Rejected("Agent profile changed after the verified report")
    return schedule(
        db, settings, project, task, run, row, (row.agent_role, row.agent_profile), plan, user, key
    )


def legacy_transitions(db, project_id, rows):
    """Recover the extra version increment only from an audit for that exact attempt."""
    kinds = {"failed": "attempt.recovered", "cancelled": "task.question_closed"}
    expected = {
        row.id: kinds[row.status]
        for row in rows
        if row.status in kinds
        and (
            (is_tester(row) and pending_tester_commit(row) and "tester_retry_version" not in row.flow)
            or interrupted_fix(row)
        )
    }
    if not expected:
        return set()
    events = db.execute(
        select(Event.attempt_id, Event.kind).where(
            Event.project_id == project_id,
            Event.attempt_id.in_(expected.keys()),
            Event.kind.in_(kinds.values()),
        )
    )
    return {attempt_id for attempt_id, kind in events if expected.get(attempt_id) == kind}


def retry_options(db, row, version, *, transitions=None):
    """Describe verification recovery consistently for dispatch, history and detail."""
    commit = pending_tester_commit(row)
    fix_kind = interrupted_fix(row)
    tester_stopped = is_tester(row) and row.status in ("failed", "cancelled")
    # A worker claim advances the task version even when no Tester session opens.
    stopped = (commit and tester_stopped) or fix_kind
    delta = 2 if stopped and row.started_at is None else repairs.FINISHED_VERSION_DELTA
    stage = None
    if (row.independent_qa or fix_kind) and row.request_version is not None:
        recorded = (row.flow or {}).get("tester_retry_version")
        expected = row.request_version + delta
        if recorded is not None:
            expected = recorded
        elif stopped:
            if transitions is None:
                transitions = legacy_transitions(db, row.project_id, [row])
            if row.id in transitions:
                expected += 1
        if version == expected:
            if fix_kind:
                stage = fix_kind
            elif commit:
                stage = "qa"
            elif tester_stopped:
                stage = "qa_fix" if row.flow.get("verdict") == "fail" else "qa"
    return dict(
        tester_handoff_sha=commit,
        retry_stage=stage,
        retry_requires_fresh=stage is None and bool(commit or tester_stopped or fix_kind),
    )


def suite_failed(runner, db, row, task, commands):
    """The trusted suite takes precedence even after a positive tester verdict."""
    from .evidence import compact_check_excerpt

    if (
        not repairs.check_failure(row.checks, commands, row.head_sha)
        or runner.stopping.is_set()
        or row.cancel_requested
    ):
        row.flow = {**row.flow, "verdict": "inconclusive"}
        runner.finish(db, row, "failed")
        return
    failures = [
        f"Check {i + 1} (exit {c['exit_code']}): " + compact_check_excerpt(c.get("output", ""), 1000)
        for i, c in enumerate(row.checks)
        if c["exit_code"]
    ]
    failed(
        runner,
        db,
        row,
        task,
        "Runner checks failed during independent verification.\n" + "\n".join(failures)[:3200],
    )
