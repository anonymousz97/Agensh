import time

from conftest import dispatch, task
from sqlalchemy import select

from agensh_factory.models import Attempt, Run, Usage, UsageFeed
from agensh_factory.telemetry import record


def test_window_summary_cost_coverage_and_unknown_rate(client, project):
    pid = project["id"]
    path = "/api/projects/" + pid + "/usage"
    now = time.time()
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, attempt["id"])
        row.generation = "gen"
        record(
            db,
            pid,
            "old",
            {"agent": "worker", "ts": now - 4000, "usage": {"input_tokens": 500, "output_tokens": 5}},
        )
        record(
            db,
            pid,
            "new",
            {
                "agent": "codex",
                "model": "sample",
                "ts": now - 60,
                "usage": {
                    "input_tokens": 90,
                    "cached_input_tokens": 50,
                    "reasoning_tokens": 5,
                    "output_tokens": 10,
                },
            },
            attempt["id"],
        )
        record(
            db,
            pid,
            "final",
            {"agent": "final-evaluation", "ts": now - 40, "usage": {"input_tokens": 40, "output_tokens": 5}},
        )
        record(db, pid, "missing", {"agent": "a", "ts": now - 5, "usage": None})
        db.add(UsageFeed(project_id=pid, source_id="rotated", state="rotated", snapshot={"state": "reset"}))
    response = client.get(path, params={"window_minutes": 60}).json()
    assert (
        response["budget_tokens"] == 100
        and response["final_tokens"] == 45
        and response["total_tokens"] == 145
    )
    assert response["burn_per_minute"] == 20 and response["missing_usage"] == 1 and response["requests"] == 3
    assert response["measured_requests"] == 2 and response["coverage"] == "partial"
    assert response["feeds"][0]["state"] == "rotated" and response["feeds"][0]["snapshot"] == {
        "state": "reset"
    }
    assert response["cached_tokens"] == 50 and response["reasoning_tokens"] == 5
    assert sum(b["input"] + b["output"] for b in response["buckets"]) == 145
    assert client.get(path).json()["budget_tokens"] == 605
    detail = client.get(path, params={"attempt_id": attempt["id"]}).json()
    assert detail["requests"] == 1 and detail["groups"][0]["generation"] == "gen"
    assert detail["groups"][0]["task_id"] == item["id"]
    with client.app.state.sessions.begin() as db:
        for record_row in db.scalars(select(Usage)):
            record_row.created_at -= 3600
    report = client.get(path).json()
    assert report["burn_per_minute"] is None
    assert client.get(path, params={"window_minutes": 60}).json()["available"] is False
    assert client.get(path, params={"window_minutes": -5}).status_code == 422


def test_usage_filters_are_intersections(client, project, repository):
    pid = project["id"]
    other = client.post("/api/projects", json={"name": "other", "repository": str(repository)}).json()
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    with client.app.state.sessions.begin() as db:
        run = Run(project_id=pid, name="other run", runtime="checks", checks=[])
        db.add(run)
    params = {"attempt_id": attempt["id"]}
    assert client.get("/api/projects/" + other["id"] + "/usage", params=params).status_code == 409
    assert (
        client.get("/api/projects/" + pid + "/usage", params={**params, "run_id": run.id}).status_code == 409
    )
    assert client.get("/api/projects/" + pid + "/usage", params=params).json()["coverage"] == "unknown"


def test_sub_five_minute_rate_and_public_labels(client, project):
    pid = project["id"]
    with client.app.state.sessions.begin() as db:
        record(
            db,
            pid,
            "recent",
            {
                "ts": time.time() - 15,
                "agent": "token=SECRET",
                "model": "https://u:password@example.org/m",
                "usage": {"input_tokens": 70, "output_tokens": 30},
            },
        )
        record(db, pid, "older", {"ts": time.time() - 90, "usage": {"input_tokens": 200, "output_tokens": 1}})
    response = client.get(f"/api/projects/{pid}/usage", params={"window_minutes": 1})
    data = response.json()
    assert data["burn_window_minutes"] == 1 and data["burn_per_minute"] == 100
    assert "SECRET" not in response.text and "u:password" not in response.text
