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


def test_usage_concurrent_readers_share_only_identical_live_queries(client, project, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from agensh_factory import telemetry

    pid = project["id"]
    url = f"/api/projects/{pid}/usage"
    entered = threading.Event()
    release = threading.Event()
    second = threading.Event()
    before = telemetry.usage_report
    calls = []

    def hold(db, project_id, run_id, *, attempt_id, window_minutes, include_efficiency=False):
        calls.append(window_minutes)
        if not window_minutes:
            if calls.count(0) > 1:
                second.set()
            entered.set()
            assert release.wait(10)
        return before(
            db,
            project_id,
            run_id,
            attempt_id=attempt_id,
            window_minutes=window_minutes,
            include_efficiency=include_efficiency,
        )

    monkeypatch.setattr(telemetry, "usage_report", hold)
    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(client.get, url)
        assert entered.wait(5)
        same = pool.submit(client.get, url)
        try:
            assert pool.submit(client.get, url + "?window_minutes=5").result(5).json()["window_minutes"] == 5
            assert not second.wait(0.25)
        finally:
            release.set()
        assert first.result().json() == same.result().json()
    assert sorted(calls) == [0, 5]
    with client.app.state.sessions.begin() as db:
        record(db, pid, "late", {"usage": {"input_tokens": 5, "output_tokens": 1}})
    assert client.get(url).json()["total_tokens"] == 6
    assert sorted(calls) == [0, 0, 5]


def test_component_counts_distinguish_absent_explicit_zero_and_legacy(client, project):
    pid = project["id"]
    path = f"/api/projects/{pid}/usage"
    with client.app.state.sessions.begin() as db:
        record(db, pid, "absent", {"agent": "old", "usage": {"input_tokens": 20, "output_tokens": 4}})
    result = client.get(path).json()
    assert result["cached_tokens"] is result["cache_creation_tokens"] is result["reasoning_tokens"] is None
    assert result["groups"][0]["cached"] is None
    assert result["component_records"] == dict(cached=0, written=0, reasoning=0)
    with client.app.state.sessions.begin() as db:
        record(
            db,
            pid,
            "zero",
            {
                "agent": "new",
                "usage": {
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cached_input_tokens": 0,
                    "cache_creation_input_tokens": 0,
                    "reasoning_tokens": 0,
                },
            },
        )
        record(db, pid, "invalid", {"agent": "new", "usage": {"input_tokens": 5, "reasoning_tokens": 2}})
        db.add(
            Usage(
                project_id=pid,
                source_key="historical",
                agent="old",
                provider="proxy",
                input_tokens=10,
                output_tokens=1,
                cached_tokens=8,
            )
        )
    result = client.get(path).json()
    assert result["component_records"] == dict(cached=2, written=1, reasoning=1)
    assert result["cached_tokens"] == 8 and result["cache_creation_tokens"] == result["reasoning_tokens"] == 0
    assert result["budget_tokens"] == 35 and result["measured_requests"] == 3
    groups = {item["agent"]: item for item in result["groups"]}
    assert groups["new"]["cached"] == 0 and groups["new"]["cached_records"] == 1
    assert groups["old"]["cached"] == 8 and groups["old"]["cached_records"] == 1
