"""Forecast the incremental cost of approved work without billing another model turn."""

from test_autonomy import attempt, goal, work
from test_runs import create_run


def path(project):
    return "/api/projects/" + project["id"] + "/goal-estimate"


def estimate(client, project, run, **kw):
    response = client.get(path(project), params={"run_id": run["id"], **kw})
    assert response.is_success, response.text
    return response.json()


def test_no_history_gives_no_cost_and_validation_is_scoped(client, project, repository):
    run = create_run(client, project, runtime="codex", model="primary", reservation_tokens=222)
    empty = estimate(client, project, run, steps=3)
    assert empty["expected"] is None and empty["upper"] is None and empty["basis"] == "insufficient"
    assert not empty["step"]["samples"] and empty["budget_left"] is None
    for steps in (0, 22, -2):
        assert client.get(path(project), params={"steps": steps, "run_id": run["id"]}).status_code == 422
    other = client.post("/api/projects", json={"name": "other", "repository": str(repository)}).json()
    assert client.get(path(other), params={"run_id": run["id"]}).status_code == 409
    assert client.get(path(project), params={"run_id": "9" * 32}).status_code == 409
    bad = create_run(client, project)
    assert client.get(path(project), params={"run_id": bad["id"]}).status_code == 409


def test_account_for_retries_review_planner_and_integration_without_double_counting_cache(client, project):
    run = create_run(client, project, runtime="codex", workflow="parallel", model="primary")
    target = create_run(
        client, project, runtime="codex", workflow="parallel", model="primary", token_limit=300
    )
    with client.app.state.sessions.begin() as db:
        for i in range(1, 6):
            old = goal(db, project, run, "completed")
            attempt(db, work(db, project, plan=old, index=0), run, "planned", tokens=40)
            step = work(db, project, plan=old, index=1)
            attempt(db, step, run, "failed", tokens=20)
            attempt(db, step, run, "tested", tokens=i * 30, repair={"round": 1})
            attempt(db, step, run, "accepted", tokens=10, flow={"kind": "qa"})
        draft = goal(db, project, target, "review")
        attempt(db, work(db, project, plan=draft, index=0), target, "planned", tokens=15)
    before = estimate(client, project, target)
    assert before["basis"] == "goals" and before["expected"] == 160 and before["upper"] == 220
    assert before["step"]["samples"] == 5 and before["step"]["median"] == 120
    # The planner has already consumed 15 tokens. A join is a regular, metered step.
    result = estimate(client, project, target, steps=3, plan_id=draft.id)
    assert result["basis"] == "steps" and result["expected"] == 360 and result["upper"] == 540
    assert result["spent"] == 15 and result["budget_left"] == 285
    assert result["over_budget"] and result["expected_total"] == 375
    assert result["step"]["match"] == "model"
    assert (
        client.get(path(project), params={"run_id": run["id"], "plan_id": draft.id, "steps": 2}).status_code
        == 409
    )


def test_estimate_does_not_charge_a_lost_handoff_external_evaluation_or_another_generation(client, project):
    from agensh_factory.models import Usage, identifier

    run = create_run(client, project, runtime="codex", workflow="parallel", model="primary")
    with client.app.state.sessions.begin() as db:
        attempt(db, work(db, project), run, "accepted", tokens=100)
        plan = goal(db, project, run, "review")
        task = work(db, project, plan=plan, index=0)
        lost = attempt(db, task, run, "failed", tokens=None, flags=["attempt.requeued"])
        lost.received_at = None
        active = attempt(db, task, run, "planned", tokens=20, recovery={"previous_id": lost.id})
        for extra in (dict(final_evaluation=True), dict(generation=identifier())):
            db.add(
                Usage(
                    project_id=project["id"],
                    run_id=run["id"],
                    attempt_id=active.id,
                    source_key=identifier(),
                    agent="planner",
                    input_tokens=1000,
                    output_tokens=50,
                    **extra,
                )
            )
    report = estimate(client, project, run, plan_id=plan.id, steps=2)
    assert report["spent"] == 20 and not report["partial"]
    assert report["expected_total"] == 220


def test_missing_data_and_unfinished_or_unrelated_profiles_are_not_training_samples(client, project):
    run = create_run(client, project, runtime="agensh", model="primary")
    with client.app.state.sessions.begin() as db:
        attempt(db, work(db, project), run, "failed", tokens=10000)
        attempt(db, work(db, project), run, "running", tokens=10000)
        attempt(db, work(db, project), run, "review", tokens=10000, telemetry_error="unknown")
        attempt(db, work(db, project), run, "accepted", tokens=None)
        attempt(db, work(db, project), run, "accepted", tokens=10000, model="secondary")
        attempt(db, work(db, project), run, "accepted", tokens=130, runtime="antigravity")
        attempt(db, work(db, project), run, "accepted", tokens=55, runtime="agensh")
    stats = estimate(client, project, run, steps=2)
    assert stats["expected"] == 110 and stats["upper"] is None
    assert stats["step"] == {"samples": 1, "median": 55, "p90": None, "match": "model"}
    assert stats["expected_total"] is None  # An unknown planning cost must stay unknown.
    fallback = create_run(client, project, runtime="codex", model="unobserved")
    report = estimate(client, project, fallback)
    assert report["expected"] is None and report["step"]["samples"] == 2
    assert report["step"]["match"] == "workflow"
    assert report["step"]["median"] == 5028


def test_estimates_use_only_delivered_steps_and_never_a_partial_plan_as_a_whole_goal(client, project):
    run = create_run(client, project, runtime="codex", workflow="parallel", model="primary")
    with client.app.state.sessions.begin() as db:
        partial = goal(db, project, run)
        attempt(db, work(db, project, plan=partial, index=0), run, "planned", tokens=20)
        attempt(db, work(db, project, plan=partial, index=1), run, "staged", tokens=80)
        work(db, project, plan=partial, index=2)
    data = estimate(client, project, run)
    assert data["expected"] is None and data["basis"] == "insufficient"
    assert data["planner"]["median"] == 20 and data["step"]["median"] == 80
    known = estimate(client, project, run, steps=2)
    assert known["expected_total"] == 180 and known["expected"] == 160
