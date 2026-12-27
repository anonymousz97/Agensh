import subprocess

from test_autonomy import attempt, goal, work
from test_runs import create_run
from test_token_forecast import estimate


def completed_goal(db, project, run, planner_tokens, step_tokens):
    plan = goal(db, project, run, "completed")
    planner = work(db, project, plan=plan, index=0)
    step = work(db, project, plan=plan, index=1)
    attempt(db, planner, run, "planned", tokens=planner_tokens)
    attempt(db, step, run, "accepted", tokens=step_tokens)


def check_forecast(client, project, target, samples, goals, planner, step, two_steps, total):
    for params, basis, expected, expected_total in (
        ({}, "goals", goals[0], goals[0]),
        ({"steps": 2}, "steps", two_steps, total),
    ):
        report = estimate(client, project, target, **params)
        for key, (median, p90) in (("goals", goals), ("planner", planner), ("step", step)):
            assert report[key] == {
                "samples": samples,
                "match": "model" if samples else None,
                "median": median,
                "p90": p90,
            }
        assert report["basis"] == (basis if samples else "insufficient")
        assert report["expected"] == expected
        assert report["expected_total"] == expected_total
        assert report["upper"] == (step[1] * 2 if params and samples >= 5 else goals[1])


def test_same_model_forecasts_use_only_previous_runs_in_each_project(client, project, repository, tmp_path):
    repo_b = tmp_path / "other"
    subprocess.run(["git", "clone", "--quiet", "--no-local", str(repository), str(repo_b)], check=True)
    response = client.post(
        "/api/projects", json={"name": "Other", "repository": str(repo_b), "checks": [["python3", "-V"]]}
    )
    assert response.status_code == 201, response.text
    other = response.json()

    profile = dict(runtime="codex", workflow="parallel", model="primary")
    history_a = create_run(client, project, **profile)
    history_b = create_run(client, other, **profile)
    with client.app.state.sessions.begin() as db:
        for cost in (100, 200, 300, 400, 500):
            completed_goal(db, other, history_b, cost, 1000 - cost)

    target_a = create_run(client, project, **profile)
    target_b = create_run(client, other, **profile)
    unknown = (None, None)
    check_forecast(client, project, target_a, 0, unknown, unknown, unknown, None, None)
    # Each goal costs 1000 even though planner and step peak on different goals.
    check_forecast(client, other, target_b, 5, (1000, 1000), (300, 500), (700, 900), 1400, 1700)

    with client.app.state.sessions.begin() as db:
        completed_goal(db, project, history_a, 11, 37)

    check_forecast(client, project, target_a, 1, (48, None), (11, None), (37, None), 74, 85)
    check_forecast(client, other, target_b, 5, (1000, 1000), (300, 500), (700, 900), 1400, 1700)
