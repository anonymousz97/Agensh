"""Exercise the HTTP authority boundary with real sessions on both databases."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from agensh_factory.auth import COOKIE
from agensh_factory.models import Event

HEADERS = {"x-factory-request": "1"}
PASSWORD = "testing-only-strong-password"


def member(client, username="alice"):
    from agensh_factory.auth import create_account

    with client.app.state.sessions.begin() as db:
        create_account(db, client.app.state.settings, username, PASSWORD)
    peer = TestClient(client.app, headers={**HEADERS, "x-username": "operator", "x-role": "owner"})
    result = peer.post("/api/login", json={"username": username, "password": PASSWORD})
    assert result.status_code == 200 and result.json()["username"] == username
    assert result.json()["role"] == "member"
    return peer


def test_logout_revokes_copied_cookie_and_header_cannot_impersonate(client):
    other = TestClient(client.app, headers={**HEADERS, "x-username": "operator", "x-role": "owner"})
    assert other.get("/api/projects").status_code == 401
    other.cookies.update(client.cookies)
    assert other.get("/api/me").status_code == 200
    assert client.post("/api/logout").status_code == 200
    assert other.get("/api/me").status_code == 401


def test_cross_origin_and_invalid_login_payload_never_echo_password(client):
    assert client.post("/api/logout", headers={"origin": "https://other.invalid"}).status_code == 403
    assert client.get("/api/me").status_code == 200
    secret = "DO-NOT-REFLECT" * 100
    response = client.post("/api/login", json={"username": "operator", "password": secret})
    assert response.status_code == 422 and "DO-NOT-REFLECT" not in response.text
    client.cookies.clear()
    client.cookies.set(COOKIE, "unsigned")
    assert client.get("/api/me").status_code == 401


def test_membership_locked_to_project_and_revoked_during_login(client, project, repository):
    peer = member(client)
    path = "/api/projects/" + project["id"]
    other = client.post("/api/projects", json={"name": "Second", "repository": str(repository)}).json()
    assert peer.get("/api/projects").json() == []
    assert peer.get(path + "/tasks").status_code == 403
    assert peer.get(path + "/runs").status_code == 403
    assert peer.get(path + "/source").status_code == 403
    assert peer.post("/api/projects", json={"name": "No", "repository": str(repository)}).status_code == 403
    assert peer.put("/api/system", json={"paused": True}).status_code == 403
    assert str(repository.parent) not in peer.get("/api/system").text
    grant = path + "/members/alice"
    assert client.put(grant, json={"role": "viewer"}).status_code == 200
    [visible] = peer.get("/api/projects").json()
    assert visible["role"] == "viewer" and visible["id"] == project["id"]
    assert str(repository) not in str(visible)
    for endpoint in ("tasks", "runs", "source", "git", "progress", "attempts/page", "events", "usage"):
        assert peer.get(path + "/" + endpoint).status_code == 200
        assert peer.get("/api/projects/" + other["id"] + "/" + endpoint).status_code == 403
    assert peer.get(path + "/members").status_code == 403
    data = {"title": "write", "criteria": "pass"}
    assert peer.post(path + "/tasks", json=data).status_code == 403
    assert peer.post(path + "/runs", json={"name": "unauthorized"}).status_code == 403
    assert peer.put(grant, json={"role": "owner"}).status_code == 403
    assert client.put(grant, json={"role": "operator"}).status_code == 200
    assert peer.post(path + "/tasks", json=data).status_code == 201
    assert peer.put(path + "/checks", json={"checks": [["echo", "unsafe"]]}).status_code == 403
    assert (
        peer.post(
            path + "/attempts/notreal/accept", json={"head_sha": "a" * 40, "reason": "cannot approve"}
        ).status_code
        == 403
    )
    assert client.put(grant, json={"role": "owner"}).status_code == 200
    assert "password" not in peer.get(path + "/members").text
    assert peer.get(path + "/members").status_code == 200
    assert peer.put("/api/system", json={"paused": True}).status_code == 403
    assert client.delete(grant).status_code == 200
    assert peer.get(path + "/tasks").status_code == 403
    assert peer.get("/api/projects").json() == []
    with client.app.state.sessions() as db:
        events = list(db.scalars(select(Event).where(Event.project_id == project["id"])))
        assert any(row.kind == "task.created" and row.actor == "alice" for row in events)
        assert any(row.kind == "member.revoked" and row.actor == "operator" for row in events)


def test_invalid_users_and_session_expiry(client, project):
    from agensh_factory.auth import create_account, reset_password
    from agensh_factory.models import LoginSession

    peer = member(client)
    with client.app.state.sessions.begin() as db:
        for invalid in ("operator", "OPERATOR", " alice", "alice", "../root", "Alice"):
            with pytest.raises(ValueError):
                create_account(db, client.app.state.settings, invalid, PASSWORD)
        reset_password(db, "alice", PASSWORD + "!")
    assert peer.get("/api/me").status_code == 401
    result = peer.post("/api/login", json={"username": "alice", "password": PASSWORD})
    assert result.status_code == 401
    assert peer.post("/api/login", json={"username": "alice", "password": PASSWORD + "!"}).status_code == 200
    with client.app.state.sessions.begin() as db:
        row = db.scalar(select(LoginSession).where(LoginSession.username == "alice"))
        row.expires_at = 0
    assert peer.get("/api/me").status_code == 401
    path = "/api/projects/" + project["id"] + "/members/"
    assert client.put(path + "operator", json={"role": "viewer"}).status_code == 409
    assert client.put(path + "missing", json={"role": "viewer"}).status_code == 409
    assert client.put(path + "alice", json={"role": "superuser"}).status_code == 422


def test_viewer_cannot_read_runner_paths_or_raw_evidence(client, project):
    from agensh_factory.models import Attempt, Task

    peer = member(client)
    path = "/api/projects/" + project["id"]
    assert client.put(path + "/members/alice", json={"role": "viewer"}).status_code == 200
    marker = "PRIVATE-FIXTURE-ONLY"
    with client.app.state.sessions.begin() as db:
        task = Task(project_id=project["id"], title="restricted", criteria="test data")
        db.add(task)
        db.flush()
        db.add(
            Attempt(
                project_id=project["id"],
                task_id=task.id,
                runtime="sync",
                workspace=marker,
                checks=[
                    {"command": ["echo", marker], "output": marker, "exit_code": 0, "head_sha": "a" * 40}
                ],
                status="failed",
                error=marker,
                idempotency_key=marker,
            )
        )
        db.add(Event(project_id=project["id"], kind="test", actor="operator", detail={"output": marker}))
    assert marker in client.get(path + "/attempts").text
    for endpoint in ("attempts", "attempts/page", "source", "events"):
        response = peer.get(path + "/" + endpoint)
        assert response.status_code == 200 and marker not in response.text
