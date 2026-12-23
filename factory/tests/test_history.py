import pytest
from sqlalchemy import event
from test_auth import member

from agensh_factory.domain import audit
from agensh_factory.models import Attempt, Event, Project, Run, Task, Usage

KINDS = ("tasks", "runs", "events")


@pytest.fixture
def projects(client):
    with client.app.state.sessions.begin() as db:
        rows = [Project(name=name, repository="fixture") for name in ("First", "Other")]
        db.add_all(rows)
        db.flush()
        return [row.id for row in rows]


def record(kind, project_id, **values):
    model, fields = {
        "tasks": (Task, {"title": "Task", "criteria": "Pass"}),
        "runs": (Run, {"name": "Run", "runtime": "checks", "checks": []}),
        "events": (Event, {"kind": "test", "actor": "operator"}),
    }[kind]
    return model(project_id=project_id, **{**fields, **values})


def page(client, path, **params):
    response = client.get(path + "/page", params=params)
    assert response.status_code == 200, response.text
    result = response.json()
    assert set(result) == {"items", "next_cursor"}
    return result


@pytest.mark.parametrize("kind", KINDS)
def test_ties_inserts_and_legacy_lists(client, projects, kind):
    project, other = projects
    path = f"/api/projects/{project}/{kind}"
    assert page(client, path) == {"items": [], "next_cursor": None}
    with client.app.state.sessions.begin() as db:
        rows = [record(kind, project, id=f"{i:032x}", created_at=10.125 + i % 2) for i in range(150)]
        db.add_all(rows)
        db.add(record(kind, other, created_at=100))
    expected = [row.id for row in sorted(rows, key=lambda r: (r.created_at, r.id), reverse=True)]
    first = page(client, path)
    assert [row["id"] for row in first["items"]] == expected[:50]
    with client.app.state.sessions.begin() as db:
        db.add(record(kind, project, id="f" * 32, created_at=first["items"][-1]["created_at"]))
        db.add(record(kind, project, created_at=20))
    rest = page(client, path, limit=100, cursor=first["next_cursor"])
    assert [row["id"] for row in rest["items"]] == expected[50:]
    assert rest["next_cursor"] is None
    assert page(client, path, limit=1)["items"][0]["created_at"] == 20
    legacy = client.get(path).json()
    assert isinstance(legacy, list) and len(legacy) == 100


@pytest.mark.parametrize("kind", KINDS)
def test_invalid_pages_and_cross_scope_cursors(client, projects, kind):
    project, other = projects
    with client.app.state.sessions.begin() as db:
        db.add_all([record(kind, project), record(kind, project)])
    base = f"/api/projects/{project}"
    path = f"{base}/{kind}"
    cursor = page(client, path, limit=1)["next_cursor"]
    for limit in (0, -1, 101, "1.5"):
        assert client.get(path + "/page", params={"limit": limit}).status_code == 422
    tampered = cursor[:-1] + ("A" if cursor[-1] != "A" else "B")
    for invalid in ("", "x" * 1025, "invalid", tampered):
        assert client.get(path + "/page", params={"cursor": invalid}).status_code == 422
    for target in [f"/api/projects/{other}/{kind}", *(f"{base}/{k}" for k in KINDS if k != kind)]:
        assert client.get(target + "/page", params={"cursor": cursor}).status_code == 422
    assert client.get(f"/api/projects/missing/{kind}/page").status_code == 409
    client.cookies.clear()
    assert client.get(path + "/page", params={"cursor": cursor}).status_code == 401


def test_task_status_and_cursor(client, projects):
    project, _ = projects
    path = f"/api/projects/{project}/tasks"
    with client.app.state.sessions.begin() as db:
        for i, status in enumerate(("done", "backlog", "done", "backlog")):
            db.add(record("tasks", project, status=status, created_at=i))
    first = page(client, path, status="done", limit=1)
    cursor = first["next_cursor"]
    second = page(client, path, status="done", cursor=cursor)
    assert [row["created_at"] for row in first["items"] + second["items"]] == [2, 0]
    for params in ({}, {"status": "backlog"}):
        assert client.get(path + "/page", params={"cursor": cursor, **params}).status_code == 422
    for status in ("", "x" * 21):
        assert client.get(path + "/page", params={"status": status}).status_code == 422


def test_run_events_include_audit_and_attempt_rows(client, projects):
    project, other = projects
    path = f"/api/projects/{project}/events"
    with client.app.state.sessions.begin() as db:
        run, sibling, foreign = [record("runs", p) for p in (project, project, other)]
        task = record("tasks", project)
        db.add_all([run, sibling, foreign, task])
        db.flush()
        attempt = Attempt(
            project_id=project, run_id=run.id, task_id=task.id, runtime="checks", idempotency_key="test"
        )
        db.add(attempt)
        db.flush()
        audit(db, project, "run.created", "operator", {"run_id": run.id})
        audit(db, project, "attempt.queued", "operator", attempt_id=attempt.id)
        audit(db, project, "run.stopped", "operator", {"run_id": sibling.id})
        audit(db, project, "unrelated", "operator")
        audit(db, other, "foreign", "operator", {"run_id": run.id})
    first = page(client, path, run_id=run.id, limit=1)
    cursor = first["next_cursor"]
    second = page(client, path, run_id=run.id, cursor=cursor)
    assert sorted(row["kind"] for row in first["items"] + second["items"]) == [
        "attempt.queued",
        "run.created",
    ]
    for params in ({}, {"run_id": sibling.id}):
        assert client.get(path + "/page", params={"cursor": cursor, **params}).status_code == 422
    for run_id in ("", "x" * 33):
        assert client.get(path + "/page", params={"run_id": run_id}).status_code == 422
    response = client.get(path + "/page", params={"cursor": cursor, "run_id": foreign.id})
    assert response.status_code == 409 and response.json()["detail"] == "Run not found in this project"


def test_run_totals_use_one_grouped_query(client, projects):
    project, _ = projects
    with client.app.state.sessions.begin() as db:
        engine = db.get_bind()
        runs = [record("runs", project) for _ in range(12)]
        db.add_all(runs)
        db.flush()
        for i, index in enumerate((0, 0, 1, 1)):
            db.add(
                Usage(
                    project_id=project,
                    run_id=runs[index].id,
                    agent="test",
                    source_key=str(i),
                    input_tokens=10,
                    cached_tokens=8,
                    output_tokens=2,
                    final_evaluation=i == 3,
                )
            )
    queries = []

    @event.listens_for(engine, "before_cursor_execute")
    def record_query(connection, cursor, statement, parameters, context, executemany):
        if "usage" in statement.lower():
            queries.append(statement)

    items = page(client, f"/api/projects/{project}/runs")["items"]
    totals = {row["id"]: row["used_tokens"] for row in items}
    assert [totals[run.id] for run in runs] == [24, 12] + [0] * 10
    assert len(queries) == 1


def test_viewer_requires_membership_and_gets_public_fields(client, projects):
    project, other = projects
    base = f"/api/projects/{project}"
    peer = member(client)
    marker = "PRIVATE-FIXTURE"
    with client.app.state.sessions.begin() as db:
        db.add(record("tasks", project))
        db.add(record("runs", project, checks=[[marker]], preflight={"output": marker}))
        db.add(record("events", project, source_key=marker, detail={"output": marker}))
    assert client.put(base + "/members/alice", json={"role": "viewer"}).status_code == 200
    for kind in KINDS:
        path = f"{base}/{kind}"
        assert peer.get(f"/api/projects/{other}/{kind}/page").status_code == 403
        if kind != "tasks":
            assert marker in str(page(client, path)["items"])
        items = page(peer, path)["items"]
        assert items and marker not in str(items)
