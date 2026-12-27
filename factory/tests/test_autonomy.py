"""One goal per plan or standalone agent task. Checks, syncs and human gates are separate."""

import time

from sqlalchemy import event, insert
from test_auth import member
from test_runs import create_run

from agensh_factory.domain import audit
from agensh_factory.models import Attempt, Task, WorkPlan, identifier
from agensh_factory.telemetry import record


def url(project):
    return "/api/projects/" + project["id"] + "/autonomy"


def work(db, project, run=None, *, plan=None, index=None, title="Task"):
    item = Task(
        project_id=project["id"], title=title, criteria="test", plan_id=plan and plan.id, plan_step=index
    )
    db.add(item)
    db.flush()
    return item


def goal(db, project, run, state="running"):
    plan = WorkPlan(
        project_id=project["id"],
        run_id=run["id"],
        created_by="operator",
        request_key=identifier(),
        goal="A shared goal",
        state=state,
        steps=[],
    )
    db.add(plan)
    db.flush()
    return plan


def attempt(db, item, run, status, *, tokens=50, flags=(), runtime="codex", model="primary", **extra):
    row = Attempt(
        task_id=item.id,
        project_id=item.project_id,
        run_id=run and run["id"],
        status=status,
        runtime=runtime,
        idempotency_key=identifier(),
        requested_by="operator",
        agent_role="tester" if extra.get("flow", {}).get("kind") == "qa" else "developer",
        agent_profile={"model": model, "note": "never publish profile"},
        generation=identifier(),
        received_at=time.time() if status != "queued" else None,
        started_at=time.time() if status != "queued" else None,
        ended_at=time.time() if status not in ("queued", "running") else None,
        head_sha="a" * 40,
        **extra,
    )
    db.add(row)
    db.flush()
    item.status = {"queued": "assigned", "accepted": "done"}.get(status, status)
    if status == "accepted":
        item.accepted_attempt_id = row.id
    if status == "staged":
        item.staged_attempt_id = row.id
    if tokens is not None:
        assert record(
            db,
            item.project_id,
            identifier(),
            {
                "model": model,
                "usage": {"input_tokens": tokens, "output_tokens": 0, "cached_input_tokens": tokens // 2},
            },
            row.id,
        )
    for kind in flags:
        audit(db, item.project_id, kind, "operator", {"private": "never publish log"}, row.id)
    return row


def read(client, project, **params):
    result = client.get(url(project), params=params)
    assert result.is_success, result.text
    assert "never publish" not in result.text
    return result.json()


def test_one_goal_from_approved_parallel_steps_with_qa_and_automatic_repair(client, project):
    run = create_run(client, project, runtime="codex", workflow="parallel")
    with client.app.state.sessions.begin() as db:
        plan = goal(db, project, run)
        planner = work(db, project, plan=plan, index=0)
        attempt(db, planner, run, "planned", flags=["plan.approved"])
        for n in (1, 2, 3):
            step = work(db, project, plan=plan, index=n)
            failed = attempt(db, step, run, "failed", flags=["codex.optimization.warning"])
            attempt(db, step, run, "tested", repair={"round": 1, "continued": False, "source_id": failed.id})
            attempt(db, step, run, "review" if n == 3 else "staged", flow={"kind": "qa", "verdict": "pass"})
        attempt(db, work(db, project), run, "accepted", runtime="sync", tokens=20000)
        attempt(db, work(db, project), None, "accepted", runtime="checks", tokens=20000)
    res = read(client, project)
    [row] = res["goals"]
    summary = res["summary"]
    assert row["id"] == plan.id and row["kind"] == "plan" and row["steps"] == 3
    assert row["outcome"] == "review" and row["autonomous"] and row["interventions"] == 0
    assert row["attempts"] == 10 and row["auto_fixes"] == 3 and row["testers"] == 3
    assert row["tokens"] == 500 and row["cached"] == 250 and row["partial"] is False
    assert summary["evaluated"] == summary["autonomous"] == summary["review"] == 1
    assert summary["accepted"] == 0 and summary["accepted_autonomous"] == 0


def test_interventions_are_not_mistaken_for_automatic_repairs_or_fresh_tasks(client, project):
    run = create_run(client, project, runtime="codex", workflow="verified")
    with client.app.state.sessions.begin() as db:
        task = work(db, project)
        attempt(db, task, run, "failed")
        attempt(db, task, run, "tested", repair={"round": 1, "continued": False})
        attempt(db, task, run, "failed", flow={"kind": "qa", "verdict": "fail"})
        attempt(db, task, run, "tested", flow={"kind": "qa_fix", "round": 2})
        attempt(db, task, run, "question", flags=["task.question"], flow={"kind": "qa", "verdict": "fail"})
        attempt(db, task, run, "tested", flags=["task.answered"], flow={"kind": "qa_fix", "continued": True})
        attempt(db, task, run, "accepted", flow={"kind": "qa", "verdict": "pass"})
        second = work(db, project)
        attempt(db, second, run, "failed")
        attempt(db, second, run, "accepted", flags=["attempt.retried", "review.reassigned"])
        attempt(db, work(db, project), run, "accepted")
        attempt(db, work(db, project), run, "running", tokens=None)
        attempt(db, work(db, project), run, "question", flags=["repair.question"])
    res = read(client, project, run_id=run["id"])
    summary = res["summary"]
    assert summary["accepted"] == 3 and summary["accepted_autonomous"] == 1
    assert summary["evaluated"] == 4 and summary["autonomous"] == 1
    assert summary["active"] == 1 and summary["blocked"] == 1
    assert summary["questions"] == 2 and summary["answers"] == 1 and summary["auto_fixes"] == 2
    assert summary["manual_retries"] == 1
    sample = next(x for x in res["goals"] if x["id"] == task.id)
    assert sample["interventions"] == 1 and not sample["autonomous"]
    assert sample["attempts"] == 7 and sample["tokens"] == 350


def test_history_never_borrows_approval_from_another_run_or_leaks_a_draft(client, project):
    run = create_run(client, project, runtime="codex")
    later = create_run(client, project, runtime="codex")
    with client.app.state.sessions.begin() as db:
        task = work(db, project)
        attempt(db, task, run, "failed", tokens=None)
        attempt(db, task, later, "accepted", tokens=300)
        draft = goal(db, project, run, "review")
        attempt(db, work(db, project, plan=draft, index=0), run, "planned", tokens=0)
    old = read(client, project, run_id=run["id"])
    assert old["summary"]["approval"] == 1 and old["summary"]["evaluated"] == 1
    assert old["summary"]["accepted"] == 0
    former = next(x for x in old["goals"] if x["id"] == task.id)
    assert former["outcome"] == "blocked" and former["tokens"] is None and former["partial"]
    assert read(client, project)["summary"]["manual_retries"] == 1
    assert read(client, project, run_id=later["id"])["summary"]["accepted"] == 1
    assert member(client).get(url(project)).status_code == 403
    assert client.get(url(project), params={"run_id": "5" * 32}).status_code == 409


def test_technical_requeue_is_not_intervention_and_missing_data_never_becomes_zero(client, project):
    run = create_run(client, project, runtime="codex", auto_recover=True)
    with client.app.state.sessions.begin() as db:
        item = work(db, project)
        parent = attempt(db, item, run, "failed", tokens=None, flags=["attempt.requeued"])
        parent.received_at = None
        child = attempt(
            db,
            item,
            run,
            "review",
            tokens=120,
            recovery={"previous_id": parent.id, "round": 1},
            flags=["attempt.waiting", "attempt.resumed"],
        )
        record(db, project["id"], identifier(), {"usage": None}, child.id)
        # A log field and an unmatched ledger entry must never become goal figures.
        record(
            db,
            project["id"],
            identifier(),
            {"agent": "final-evaluation", "usage": {"input_tokens": 5000, "output_tokens": 2}},
        )
    [row] = read(client, project)["goals"]
    assert row["tokens"] == 120 and row["partial"] and row["autonomous"]
    assert row["requeues"] == 1 and row["provider_waits"] == 1 and row["manual_retries"] == 0


def test_manual_intermediate_approval_and_plan_resume_are_counted(client, project):
    run = create_run(client, project, runtime="codex", workflow="verified")
    with client.app.state.sessions.begin() as db:
        plan = goal(db, project, run, "completed")
        attempt(db, work(db, project, plan=plan, index=0), run, "planned")
        for index in (1, 2):
            attempt(db, work(db, project, plan=plan, index=index), run, "accepted")
        audit(db, project["id"], "plan.resumed", "operator", {"plan_id": plan.id, "run_id": run["id"]})
    [row] = read(client, project)["goals"]
    assert row["intermediate_reviews"] == 1 and row["interventions"] == 2
    assert row["outcome"] == "accepted" and not row["autonomous"]


def test_only_renewals_crossed_by_the_same_goal_count_as_interventions(client, project):
    from agensh_factory.models import Run, RunCommand

    run = create_run(client, project, runtime="codex", workflow="parallel")
    with client.app.state.sessions.begin() as db:
        db.get(Run, run["id"]).renewed_at = 30.0
        plan = goal(db, project, run, "completed")
        attempt(db, work(db, project, plan=plan, index=0), run, "planned", created_at=10.0)
        attempt(db, work(db, project, plan=plan, index=1), run, "accepted", created_at=20.0)
        standalone = work(db, project)
        attempt(db, standalone, run, "accepted", created_at=11.0)
        for n, (when, action, result) in enumerate(
            [
                (5, "renew", "succeeded"),
                (12, "renew", "failed"),
                (13, "start", "succeeded"),
                (15, "renew", "succeeded"),
                (30, "renew", "succeeded"),
            ],
            1,
        ):
            db.add(
                RunCommand(
                    run_id=run["id"],
                    version=n,
                    actor="operator",
                    idempotency_key=f"action-{n}",
                    created_at=when,
                    action=action,
                    state=result,
                )
            )
    result = read(client, project, run_id=run["id"])
    by_kind = {g["kind"]: g for g in result["goals"]}
    assert result["summary"]["renewals"] == 1
    assert by_kind["plan"]["interventions"] == 1 and not by_kind["plan"]["autonomous"]
    assert by_kind["task"]["renewals"] == 0 and by_kind["task"]["autonomous"]


def test_unstarted_steps_and_failed_review_cannot_look_complete(client, project):
    run = create_run(client, project, runtime="codex", workflow="parallel")
    with client.app.state.sessions.begin() as db:
        plan = goal(db, project, run)
        attempt(db, work(db, project, plan=plan, index=0), run, "planned")
        attempt(db, work(db, project, plan=plan, index=1), run, "staged")
        work(db, project, plan=plan, index=2)
        second = goal(db, project, run)
        attempt(db, work(db, project, plan=second, index=0), run, "planned")
        attempt(db, work(db, project, plan=second, index=1), run, "failed", flow={"kind": "qa"})
    rows = {r["id"]: r for r in read(client, project)["goals"]}
    assert rows[plan.id]["steps"] == 2 and rows[plan.id]["outcome"] == "active"
    assert rows[second.id]["outcome"] == "blocked" and not rows[second.id]["autonomous"]


def test_refused_handoff_inconsistent_acceptance_and_stopped_plan_are_not_active(client, project):
    from agensh_factory.models import Run

    run = create_run(client, project, runtime="codex", workflow="parallel")
    with client.app.state.sessions.begin() as db:
        broken = work(db, project)
        attempt(db, broken, run, "tested", independent_qa=True, error="Verification handoff blocked")
        broken.status = "failed"
        stale = work(db, project)
        attempt(db, stale, run, "accepted")
        stale.status = "failed"
        plan = goal(db, project, run)
        attempt(db, work(db, project, plan=plan, index=0), run, "planned")
        attempt(db, work(db, project, plan=plan, index=1), run, "staged")
        work(db, project, plan=plan, index=2)
        db.get(Run, run["id"]).state = "stopped"
    summary = read(client, project)["summary"]
    assert summary["blocked"] == summary["evaluated"] == 3
    assert summary["active"] == summary["autonomous"] == 0


def test_recovered_revision_does_not_count_a_second_user_request(client, project):
    run = create_run(client, project, runtime="codex")
    with client.app.state.sessions.begin() as db:
        task = work(db, project)
        attempt(db, task, run, "rejected")
        version = {"kind": "revision"}
        lost = attempt(
            db,
            task,
            run,
            "failed",
            flow=version,
            tokens=None,
            flags=["review.reassigned", "attempt.requeued"],
        )
        lost.received_at = None
        attempt(db, task, run, "review", flow=version, recovery={"previous_id": lost.id})
    [row] = read(client, project)["goals"]
    assert row["outcome"] == "review"
    assert row["manual_retries"] == row["interventions"] == row["requeues"] == 1


def test_recent_window_includes_timestamp_ties_and_older_costs(client, project):
    with client.app.state.sessions.begin() as db:
        tasks = sorted([work(db, project) for _ in range(15)], key=lambda t: t.id, reverse=True)
        attempt(db, tasks[0], None, "failed", created_at=1.0, tokens=9, flags=["attempt.waiting"])
        # The two highest goal IDs have the lowest attempt IDs at the cutoff.
        for index, item in enumerate(tasks):
            attempt(db, item, None, "review", id=f"{index + 1:032x}", created_at=2.0, tokens=3)
    result = read(client, project, limit=2)
    assert result["truncated"]
    first, second = result["goals"]
    assert [first["id"], second["id"]] == [t.id for t in tasks[:2]]
    assert first["tokens"] == 12 and first["attempts"] == 2 and first["provider_waits"] == 1
    assert second["tokens"] == 3 and second["attempts"] == 1


def test_busy_plan_cannot_hide_older_goals_or_its_own_planner(client, project):
    run = create_run(client, project, runtime="codex", workflow="parallel")
    with client.app.state.sessions.begin() as db:
        plan = goal(db, project, run)
        attempt(db, work(db, project, plan=plan, index=0), run, "planned", created_at=1.0, tokens=11)
        attempt(db, work(db, project), run, "accepted", created_at=2.0)
        prior = work(db, project)
        attempt(db, prior, run, "accepted", created_at=3.0)
        for position in range(1, 16):
            step = work(db, project, plan=plan, index=position)
            attempt(db, step, run, "staged" if position < 15 else "review", created_at=4.0 + position)
        attempt(db, work(db, project), None, "review")
    result = read(client, project, run_id=run["id"], limit=2)
    assert result["truncated"]
    first, second = result["goals"]
    assert first["id"] == plan.id and first["steps"] == 15
    assert first["attempts"] == 16 and first["tokens"] == 11 + 15 * 50
    assert second["id"] == prior.id


def test_large_cohort_keeps_older_charges_when_attempt_ids_exceed_lookup_limit(client, project):
    with client.app.state.sessions.begin() as db:
        item = work(db, project)
        attempt(db, item, None, "failed", created_at=1, tokens=11)
        db.execute(
            insert(Attempt),
            [
                dict(
                    task_id=item.id,
                    project_id=item.project_id,
                    idempotency_key=identifier(),
                    runtime="codex",
                    status="cancelled",
                    created_at=2 + i,
                    requested_by="operator",
                )
                for i in range(500)
            ],
        )
        attempt(db, item, None, "review", created_at=1000, tokens=13)
        attempt(db, work(db, project), None, "review", created_at=500, tokens=2000)
    result = read(client, project, limit=1)
    assert result["truncated"]
    [row] = result["goals"]
    assert row["id"] == item.id and row["tokens"] == 24 and row["attempts"] == 502


def test_counted_window_and_query_count_remain_bounded(client, project):
    with client.app.state.sessions.begin() as db:
        engine = db.get_bind()
        for i in range(55):
            attempt(db, work(db, project, title="Task " + str(i)), None, "review", tokens=10)
    calls = []

    def observe(conn, cursor, statement, *args):
        if statement.strip().upper().startswith("SELECT"):
            calls.append(statement[:55])

    event.listen(engine, "before_cursor_execute", observe)
    try:
        result = read(client, project, limit=50)
        assert len(result["goals"]) == result["summary"]["evaluated"] == 50
        assert result["truncated"] and result["goals"][0]["title"] == "Task 54"
        assert len(calls) < 18
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert client.get(url(project), params={"limit": 201}).status_code == 422
