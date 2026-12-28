"""Receipt-bound clarification for ordinary assignments and plan turns."""

import time

from sqlalchemy import select

from . import repairs
from .agents import requested_runtime
from .domain import Rejected, audit, enqueue, get_project, get_task
from .models import Attempt, Control, Run
from .plan_protocol import Question, checked


def store(db, task, row, text):
    message = dict(attempt_id=row.id, question=text, asked_at=time.time())
    if not task.plan_id:
        message["kind"] = "clarify"
    task.plan_dialogue = [*(task.plan_dialogue or []), message]
    audit(
        db,
        row.project_id,
        "plan.question" if task.plan_id else "task.question",
        "runner",
        dict(task_id=task.id, plan_id=task.plan_id, run_id=row.run_id, base_sha=row.base_sha),
        row.id,
    )
    return "question"


def no_change(task, row, final):
    """A clean tree isn't evidence of fulfilling a request to change software."""
    kind = (task.agent or {}).get("kind", "general")
    if final and final.strip().endswith(("?", "？")):
        # Compatibility with a plain, stand-alone question. Do not expose a
        # multi-line owner report through an operator's notification.
        line = final.strip().splitlines()[-1].strip()
        if len(line) <= 1000:
            try:
                return Question(question=checked(line))
            except ValueError:
                pass
    if not final or not final.strip():
        if kind == "general" and not row.independent_qa and not task.plan_id:
            # No public request for clarification or deliverable. Do not infer a product decision.
            raise Rejected(
                "Agent completed without a report or change. Review the assignment before retrying"
            )
        return Question(
            question="Chưa nhận được kết quả cuối từ agent. Bạn muốn agent kiểm tra hoặc báo cáo thêm điều gì?"
        )
    if (
        kind in ("research", "review")
        or (row.agent_profile or {}).get("permissions") != "workspace-write"
        or kind == "general"
        and row.agent_role in ("reviewer", "tester", "architect")
    ):
        return None
    return Question(
        question=(
            "Agent chưa tạo thay đổi trên bản được giao. Bạn muốn sửa cụ thể phần nào? "
            "Nếu chỉ cần báo cáo, hãy đóng câu hỏi và chọn loại công việc nghiên cứu."
        )
    )


def record(db, project_id, attempt_id):
    row = db.get(Attempt, attempt_id)
    if not row or row.project_id != project_id or row.status != "question":
        raise Rejected("Question not found in this project")
    task = get_task(db, project_id, row.task_id)
    message = (task.plan_dialogue or [{}])[-1]
    if task.plan_id or message.get("kind") != "clarify" or message.get("attempt_id") != row.id:
        raise Rejected("Refresh the latest task question")
    return row, task, message


def pending(db, row, task, message):
    latest = db.scalar(
        select(Attempt.id)
        .where(Attempt.task_id == task.id, Attempt.project_id == row.project_id)
        .order_by(Attempt.created_at.desc(), Attempt.id.desc())
        .limit(1)
    )
    if (
        latest != row.id
        or task.status != "question"
        or row.request_version is None
        or task.version != row.request_version + repairs.FINISHED_VERSION_DELTA
        or "answer" in message
    ):
        raise Rejected("This question is no longer pending")


def available(db, settings, row):
    run = db.get(Run, row.run_id) if row.run_id else None
    if row.run_id and (not run or run.project_id != row.project_id):
        raise Rejected("Unknown run")
    if db.get(Control, 1).restore_id or not repairs.run_open(run):
        raise Rejected("Run or restore state prevents continuation")
    if reason := repairs.model_block(db, row, run):
        raise Rejected(reason)
    if row.flow:
        from .continuations import source_for

        source_for(
            db,
            settings,
            get_project(db, row.project_id),
            get_task(db, row.project_id, row.task_id),
            run,
            row.flow,
        )
    if row.repair:
        repairs.verify_pin(settings, get_project(db, row.project_id), row.repair)
    return run


def can_reverify(row):
    return bool(
        row
        and row.status == "question"
        and row.independent_qa
        and row.agent_role == "tester"
        and row.native_session
        and (row.agent_profile or {}).get("permissions") == "read-only"
        and (row.flow or {}).get("kind") == "qa"
        and row.flow.get("verdict") == "fail"
    )


def resume(db, settings, row, task, message, payload, user):
    reverify = getattr(payload, "reverify", False)
    if "answer" in message:
        if (
            message["answer"] == payload.answer
            and message["answered_by"] == user
            and bool(message.get("reverify")) == reverify
        ):
            return
        raise Rejected("Another response was already recorded")
    pending(db, row, task, message)
    run = available(db, settings, row)
    if reverify:
        if not can_reverify(row):
            raise Rejected("A read-only recheck requires a failed Tester question")
        message = {**message, "reverify": True}
    task.plan_dialogue = [
        *task.plan_dialogue[:-1],
        {**message, "answer": payload.answer, "answered_by": user, "answered_at": time.time()},
    ]
    task.status = "ready"
    db.flush()
    child = followup(db, settings, row, task, run, user)
    audit(
        db,
        row.project_id,
        "task.answered",
        user,
        dict(task_id=task.id, run_id=row.run_id, previous_id=row.id),
        child.id,
    )


def followup(db, settings, row, task, run, user):
    from . import checkpoints, verification

    child = _schedule(db, settings, row, task, run, user)
    if verification.is_tester(row) and verification.is_tester(child):
        checkpoints.bind_answer(db, task, row, child)
    return child


def _schedule(db, settings, row, task, run, user):
    from . import verification

    response = (task.plan_dialogue or [{}])[-1]
    if response.get("reverify"):
        return verification.recheck_only(db, settings, task, run, row, user)
    if response.get("repair_integration"):
        from .integration_repair import route

        if verification.is_tester(row):
            return verification.fix(db, settings, row, user, continued=row.flow["round"] >= repairs.LIMIT)
        project = get_project(db, task.project_id)
        flow = dict(row.flow)
        developer = route(db, settings, project, task, run, row, flow)
        return verification.schedule(
            db,
            settings,
            project,
            task,
            run,
            row,
            (developer.agent_role, developer.agent_profile),
            flow,
            user,
            "answer:" + row.id,
        )
    if verification.is_tester(row) and row.flow.get("verdict") == "fail":
        return verification.fix(db, settings, row, user, continued=True)
    if row.repair:
        return repairs.followup(
            db, settings, get_project(db, row.project_id), task, run, row, user, row.repair
        )
    else:
        return enqueue(
            db,
            row.project_id,
            task.id,
            task.version,
            requested_runtime(row),
            "answer:" + row.id,
            user,
            row.run_id,
            pinned_agent=(row.agent_role, row.agent_profile),
            flow=row.flow,
            from_plan=bool(task.plan_id),
            independent_qa=row.independent_qa,
        )


def close(db, row, task, user, reason="operator"):
    from .verification import record_tester_retry_version

    message = (task.plan_dialogue or [{}])[-1]
    if task.plan_id and reason == "restore":
        if row.project_id != task.project_id or row.task_id != task.id or message.get("attempt_id") != row.id:
            raise Rejected("Question does not match this plan")
    else:
        _, _, message = record(db, row.project_id, row.id)
    pending(db, row, task, message)
    row.status, row.error = "cancelled", "Clarification closed"
    task.status, task.version, task.updated_at = "cancelled", task.version + 1, time.time()
    record_tester_retry_version(row, task.version)
    audit(db, row.project_id, "task.question_closed", user, dict(task_id=task.id, reason=reason), row.id)
