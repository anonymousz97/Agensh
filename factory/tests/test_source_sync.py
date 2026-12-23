from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from agensh_factory.gitops import git
from agensh_factory.runner import Runner


@pytest.fixture
def runner(settings):
    worker = Runner(settings)
    yield worker
    worker.pool.shutdown()
    worker.engine.dispose()


def change(repo, content, name="README.md"):
    (repo / name).write_text(content)
    git(repo, "add", "--", name)
    git(repo, "commit", "-qm", "Change source")
    return git(repo, "rev-parse", "HEAD")


def prepare(client, project, repository):
    base = git(repository, "rev-parse", "HEAD")
    head = change(repository, "A new revision")
    path = f"/api/projects/{project['id']}"
    view = client.get(path + "/source")
    assert view.status_code == 200
    assert (view.json()["base_sha"], view.json()["source_sha"]) == (base, head)
    return path, dict(base_sha=base, source_sha=head, idempotency_key="sync-request-0001")


def finish(runner, client, path, attempt):
    runner.tick()
    for f in list(runner.futures):
        f.result(timeout=20)
    return next(a for a in client.get(path + "/attempts").json() if a["id"] == attempt["id"])


def test_sync_is_idempotent_preserves_dirty_source_and_requires_review(client, project, repository, runner):
    path, request = prepare(client, project, repository)
    (repository / "README.md").write_text("operator's uncommitted work")

    def post(_):
        with TestClient(client.app, headers={"x-factory-request": "1"}) as other:
            other.cookies.update(client.cookies)
            return other.post(path + "/sync", json=request)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(post, range(2)))
    assert all(r.status_code == 202 for r in responses)
    attempt = responses[0].json()
    assert responses[1].json()["id"] == attempt["id"]
    assert len(client.get(path + "/tasks").json()) == 1
    assert client.post(path + "/sync", json={**request, "source_sha": "0" * 40}).status_code == 409
    row = finish(runner, client, path, attempt)
    assert row["status"] == "review" and row["head_sha"] == request["source_sha"]
    assert row["checks"][0]["head_sha"] == row["head_sha"]
    assert client.get(path + "/source").json()["base_sha"] == request["base_sha"]
    approval = {"head_sha": row["head_sha"], "reason": "Reviewed the source delta and pinned checks"}
    assert client.post(path + f"/attempts/{row['id']}/accept", json=approval).status_code == 200
    assert client.get(path + "/source").json()["base_sha"] == request["source_sha"]
    assert (repository / "README.md").read_text() == "operator's uncommitted work"
    assert git(repository, "rev-parse", "HEAD") == request["source_sha"]
    assert client.post(path + "/sync", json=request).json()["id"] == row["id"]


@pytest.mark.parametrize("when", ["queued", "review"])
def test_moved_source_invalidates_sync(client, project, repository, runner, when):
    path, request = prepare(client, project, repository)
    attempt = client.post(path + "/sync", json=request).json()
    if when == "queued":
        change(repository, "later")
    row = finish(runner, client, path, attempt)
    if when == "queued":
        assert row["status"] == "failed" and not row["checks"]
    else:
        assert row["status"] == "review"
        change(repository, "later")
        response = client.post(
            path + f"/attempts/{row['id']}/accept",
            json={"head_sha": row["head_sha"], "reason": "Attempt stale sync approval"},
        )
        assert response.status_code == 409
    assert client.get(path + "/source").json()["base_sha"] == request["base_sha"]


def test_source_conflict_is_recorded_and_never_merged(client, project, repository, runner, tmp_path):
    path = f"/api/projects/{project['id']}"
    mirror = runner.settings.data / "projects" / project["id"] / "repository.git"
    copy = tmp_path / "other"
    git(tmp_path, "clone", str(mirror), str(copy))
    git(copy, "config", "user.name", "Tests")
    git(copy, "config", "user.email", "worker@example.org")
    base = change(copy, "accepted changes")
    git(copy, "push", "origin", "main")
    head = change(repository, "incoming changes")
    response = client.post(
        path + "/sync", json=dict(base_sha=base, source_sha=head, idempotency_key="sync-diverged")
    )
    assert response.status_code == 202
    row = finish(runner, client, path, response.json())
    assert row["status"] == "failed"
    [conflict] = client.get(path + "/conflicts").json()
    assert conflict["status"] == "confirmed" and conflict["files"] == ["README.md"]
    assert conflict["base_sha"] == base and conflict["head_sha"] == head and not conflict["stale"]
    assert git(mirror, "rev-parse", "main") == base
    assert git(repository, "status", "--porcelain") == ""


def test_source_already_in_mirror_does_not_create_work(client, project, repository, runner, tmp_path):
    path = f"/api/projects/{project['id']}"
    mirror = runner.settings.data / "projects" / project["id"] / "repository.git"
    copy = tmp_path / "other"
    git(tmp_path, "clone", str(mirror), str(copy))
    git(copy, "config", "user.name", "Tests")
    git(copy, "config", "user.email", "worker@example.org")
    base = change(copy, "accepted first")
    git(copy, "push", "origin", "main")
    head = git(repository, "rev-parse", "HEAD")
    assert client.get(path + "/source").json()["integrated"]
    assert (
        client.post(
            path + "/sync", json=dict(base_sha=base, source_sha=head, idempotency_key="no-work-created")
        ).status_code
        == 409
    )
    assert client.get(path + "/tasks").json() == []
