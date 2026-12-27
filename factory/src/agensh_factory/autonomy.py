"""Separate a mandatory review from requests for help, retries and automatic work."""

from collections import Counter

from fastapi import Query

from .domain import get_project
from .gitops import redact
from .goal_history import ANSWERED, ASKED, CLOSED, MAX_GOALS, RETRIED, Cost, cohort
from .runs import scoped_run

FINAL = ("accepted", "review")
EVALUATED = (*FINAL, "blocked")
STOPPED = {"failed", "cancelled", "unknown", "question", "rejected", "unverified"}
LOOPS = {"repeated_action", "action_cycle", "optimization.repeated_failure"}
OUTCOMES = (*EVALUATED, "approval", "active", "discarded")
COUNTERS = (
    "attempts",
    "questions",
    "answers",
    "auto_fixes",
    "testers",
    "manual_retries",
    "renewals",
    "intermediate_reviews",
    "interventions",
    "requeues",
    "provider_waits",
    "loop_warnings",
)


def outcome(goal):
    plan = goal.plan
    unfinished = (
        "blocked"
        if any(s.last.run_state in ("stopped", "failed", "blocked") for s in goal.steps.values())
        else "active"
    )
    if plan:
        if plan.state == "discarded":
            return "discarded"
        if plan.state == "review":
            return "blocked" if unfinished == "blocked" else "approval"
        if plan.blocked:
            return "blocked"
    if any(step.status in STOPPED for step in goal.steps.values()):
        return "blocked"
    work = goal.work
    if not work or (plan and len(work) != plan.steps):
        return unfinished
    if all(step.status == "accepted" for step in work):
        return "accepted"
    states = {step.status for step in work}
    if states <= {"review", "accepted", "accepting", "staged"} and states & {"review", "accepting"}:
        return "review"
    return unfinished


def goal_result(goal):
    counts = Counter(renewals=goal.renewals)
    costs = Cost()
    result = outcome(goal)
    latest = max((s.last for s in goal.steps.values()), key=lambda r: (r.created_at, r.id))
    plan = goal.plan
    title = plan.goal if plan else latest.title
    if plan and plan.workflow not in ("integrated", "parallel"):
        gates = sum(s.status == "accepted" for s in goal.work)
        counts["intermediate_reviews"] = max(0, gates - int(result == "accepted"))
    for step in goal.steps.values():
        costs.include(step.cost)
        for index, row in enumerate(step.records):
            flags = goal.flags[row.id]
            counts["attempts"] += 1
            counts["questions"] += int(row.status == "question" or bool(flags & ASKED))
            counts["answers"] += int(bool(flags & ANSWERED))
            counts["testers"] += int(row.flow == "qa" and row.received_at is not None)
            counts["requeues"] += int(row.recovered)
            counts["provider_waits"] += int("attempt.waiting" in flags)
            counts["loop_warnings"] += len(flags & LOOPS)
            counts["manual_actions"] += int(bool(flags & CLOSED)) + int("attempt.recovered" in flags)
            # Retry from a task page is a fresh dispatch without a retry event.
            # Answer, repair, Tester, planner-format and technical handoffs have their own origins.
            repeat = bool(
                index
                and not row.recovered
                and not row.repair
                and not row.flow
                and row.runtime != "checks"
                and "plan.format_retry" not in flags
                and not flags & ANSWERED
            )
            retry = repeat or bool(flags & RETRIED) or (row.flow == "revision" and not row.recovered)
            counts["manual_retries"] += int(retry)
            auto = (row.repair and not row.guided_repair) or (row.flow == "qa_fix" and not row.guided_flow)
            if auto and not retry and not flags & ANSWERED and row.received_at is not None:
                counts["auto_fixes"] += 1
    counts["interventions"] = (
        counts["answers"]
        + counts["manual_retries"]
        + counts["manual_actions"]
        + counts["intermediate_reviews"]
        + counts["renewals"]
        + goal.resumes
    )
    autonomous = result in FINAL and not counts["questions"] and not counts["interventions"]
    return dict(
        id=goal.id,
        kind="plan" if plan else "task",
        title=redact(title),
        latest_attempt_id=latest.id,
        run_id=latest.run_id,
        outcome=result,
        autonomous=autonomous,
        steps=(plan.steps or 0) if plan else 1,
        **{key: counts[key] for key in COUNTERS},
        **costs.public(),
    )


def report(db, project_id, run_id=None, limit=MAX_GOALS):
    get_project(db, project_id)
    if run_id:
        scoped_run(db, project_id, run_id)
    goals, truncated = cohort(db, project_id, run_id, limit)
    items = [goal_result(g) for g in goals.values()]
    summary = {k: sum(item[k] for item in items) for k in COUNTERS}
    outcomes = Counter(item["outcome"] for item in items)
    summary.update({status: outcomes[status] for status in OUTCOMES})
    summary.update(
        evaluated=sum(outcomes[k] for k in EVALUATED),
        autonomous=sum(row["autonomous"] for row in items),
        accepted_autonomous=sum(row["autonomous"] and row["outcome"] == "accepted" for row in items),
    )
    return dict(limit=limit, truncated=truncated, summary=summary, goals=items)


def register_autonomy(app, DB, USER):
    @app.get("/api/projects/{project_id}/goal-estimate")
    def forecast(
        project_id: str,
        run_id: str,
        plan_id: str | None = None,
        steps: int | None = Query(None, ge=1, le=21),
        db=DB,
        user=USER,
    ):
        from .token_forecast import estimate

        return estimate(db, project_id, run_id, steps=steps, plan_id=plan_id)

    @app.get("/api/projects/{project_id}/autonomy")
    def goals(
        project_id: str,
        run_id: str | None = None,
        limit: int = Query(MAX_GOALS, ge=1, le=MAX_GOALS),
        db=DB,
        user=USER,
    ):
        return report(db, project_id, run_id, limit)
