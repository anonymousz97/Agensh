from concurrent.futures import ThreadPoolExecutor

from conftest import dispatch, task
from fastapi.testclient import TestClient
from sqlalchemy import select

from agensh_factory.api import create_app
from agensh_factory.db import connect
from agensh_factory.domain import Rejected, enqueue
from agensh_factory.gitops import git
from agensh_factory.models import Attempt, Task
from agensh_factory.runner import Runner


def test_auth_csrf_and_readiness(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/readyz").status_code == 200
        assert client.get("/api/projects").status_code == 401
        assert (
            client.post(
                "/api/login", json={"username": "operator", "password": "test-password-123"}
            ).status_code
            == 403
        )
        response = client.post(
            "/api/login",
            headers={"x-factory-request": "1"},
            json={"username": "operator", "password": "wrong"},
        )
        assert response.status_code == 401


def test_project_boundary_and_persistence(client, settings, project):
    assert client.post("/api/projects", json={"name": "Outside", "repository": "/etc"}).status_code == 422
    assert "password_hash" not in client.get("/api/me").text
    with TestClient(create_app(settings), headers={"x-factory-request": "1"}) as other:
        other.cookies.update(client.cookies)
        assert other.get("/api/projects").json()[0]["id"] == project["id"]


def test_tasks_dependencies_and_stale_edit(client, project):
    first = task(client, project)
    second = task(client, project, dependencies=[first["id"]])
    assert dispatch(client, project, second).status_code == 409
    path = f"/api/projects/{project['id']}/tasks/{first['id']}"
    update = {
        key: first[key] for key in ("title", "description", "criteria", "priority", "dependencies", "version")
    }
    assert client.put(path, json={**update, "dependencies": [second["id"]]}).status_code == 409
    assert client.put(path, json={**update, "title": "Updated"}).status_code == 200
    assert client.put(path, json=update).status_code == 409


def test_cross_project_dependencies_rejected(client, project, repository):
    first = task(client, project)
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    response = client.post(
        f"/api/projects/{other['id']}/tasks",
        json={"title": "Bad", "criteria": "Pass", "dependencies": [first["id"]]},
    )
    assert response.status_code == 409
    assert client.get(f"/api/projects/{other['id']}/attempts").json() == []


def test_dispatch_idempotency_and_single_owner(client, project):
    item = task(client, project)
    first = dispatch(client, project, item)
    assert first.status_code == 202
    assert dispatch(client, project, item).json()["id"] == first.json()["id"]
    assert dispatch(client, project, item, key="different-key-2").status_code == 409


def test_concurrent_assignment_compare_and_swap(client, settings, project):
    item = task(client, project)
    engine, sessions = connect(settings.database_url)

    def claim(index):
        try:
            with sessions.begin() as db:
                return enqueue(db, project["id"], item["id"], 1, "checks", f"concurrent-{index}", "test").id
        except Rejected:
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(claim, range(2)))
    assert sum(value is not None for value in results) == 1
    with sessions() as db:
        assert len(list(db.scalars(select(Attempt)))) == 1
    engine.dispose()


def test_checks_delivery_needs_review_and_revision(client, settings, project, repository):
    before = git(repository, "rev-parse", "HEAD")
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    runner = Runner(settings)
    runner.tick()
    for future in runner.futures:
        future.result(timeout=15)
    rows = client.get(f"/api/projects/{project['id']}/attempts").json()
    assert rows[0]["status"] == "review", rows
    assert client.get(f"/api/projects/{project['id']}/tasks").json()[0]["status"] == "review"
    path = f"/api/projects/{project['id']}/attempts/{attempt['id']}/accept"
    assert client.post(path, json={"head_sha": "a" * 40, "reason": "Wrong revision"}).status_code == 409
    result = client.post(
        path, json={"head_sha": rows[0]["head_sha"], "reason": "Baseline checks independently verified"}
    )
    assert result.status_code == 200, result.text
    assert client.get(f"/api/projects/{project['id']}/progress").json()["accepted"] == 1
    assert git(repository, "rev-parse", "HEAD") == before
    assert git(repository, "status", "--porcelain") == ""
    runner.pool.shutdown()


def test_failure_and_restart_do_not_redeliver(client, settings, project):
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    engine, sessions = connect(settings.database_url)
    with sessions.begin() as db:
        row = db.get(Attempt, attempt["id"])
        row.status = "running"
    runner = Runner(settings)
    runner.recover()
    runner.tick()
    with sessions() as db:
        assert db.get(Attempt, attempt["id"]).status == "unknown"
        assert db.get(Task, item["id"]).status == "blocked"
    assert dispatch(client, project, item, key="retry-after-crash").status_code == 409
    runner.pool.shutdown()
    engine.dispose()


def test_cancel_queued_works_while_paused(client, settings, project):
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    client.put("/api/system", json={"paused": True, "token_limit": 0})
    client.post(f"/api/projects/{project['id']}/attempts/{attempt['id']}/cancel")
    runner = Runner(settings)
    runner.tick()
    assert client.get(f"/api/projects/{project['id']}/attempts").json()[0]["status"] == "cancelled"
    runner.pool.shutdown()
