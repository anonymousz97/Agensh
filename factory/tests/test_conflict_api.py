from agensh_factory import conflict_jobs
from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Project


def test_command_deferred_idempotent_and_scope_checked(client, settings, project, monkeypatch):
    url = f"/api/projects/{project['id']}/conflicts"
    sessions = client.app.state.sessions
    with sessions() as db:
        repo = mirror_path(settings, db.get(Project, project["id"]))
    git(repo, "branch", "side", "main")
    sha = resolve(repo, "main")
    data = {
        "base": "main",
        "head": "side",
        "expected_base": sha,
        "expected_head": sha,
        "idempotency_key": "check-once",
    }
    assert client.post(url, json={**data, "expected_head": "0" * 40}).status_code == 409
    assert client.post(url, json={**data, "head": "main^"}).status_code == 422
    calls = []
    original = conflict_jobs.simulate

    def count(*args):
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(conflict_jobs, "simulate", count)
    first = client.post(url, json=data)
    assert first.status_code == 202 and first.json()["status"] == "queued"
    assert first.json()["checked_at"] is None and first.json()["merge_clean"] is None and not calls
    assert client.post(url, json=data).json()["id"] == first.json()["id"]
    assert client.post(url, json={**data, "head": "main"}).status_code == 409
    conflict_jobs.advance(sessions, settings)
    [result] = client.get(url).json()
    assert result["merge_clean"] and result["status"] == "clean" and result["checked_at"]
    assert "request_key" not in result and "lease_id" not in result
    assert len(calls) == 1
    git(repo, "branch", "-D", "side")
    assert client.post(url, json=data).json()["id"] == result["id"]
    assert client.get(url).json()[0]["stale"]
