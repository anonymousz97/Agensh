"""Stale parallel branches must pass fresh checks and a new review on the updated mirror."""

import pytest
from test_auth import member
from test_plans import project_path, proposed
from test_source_sync import change, finish

from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Attempt, Project, Task
from agensh_factory.runner import Runner


@pytest.fixture
def worker(settings):
    runner = Runner(settings)
    yield runner
    runner.stopping.set()
    runner.pool.shutdown()
    runner.engine.dispose()


def parallel_reviews(client, project, settings, tmp_path, same_file):
    run, path, body = proposed(client, project, workers=2)
    approved = client.post(path + "/approve", json=body).raise_for_status().json()
    with client.app.state.sessions.begin() as db:
        mirror = mirror_path(settings, db.get(Project, project["id"]))
        base = resolve(mirror, "main")
        payloads = []
        for i, item in enumerate(approved["items"][1:3]):
            row = db.get(Attempt, item["attempt_id"])
            task = db.get(Task, row.task_id)
            row.branch = "factory/" + row.id
            checkout = tmp_path / f"branch{i}"
            git(tmp_path, "clone", "--no-local", "--", str(mirror), str(checkout))
            git(checkout, "config", "user.email", "test@localhost")
            git(checkout, "config", "user.name", "Test")
            git(checkout, "checkout", "-b", row.branch, base)
            row.head_sha = change(checkout, f"branch {i}\n", "README.md" if same_file else f"step{i}.txt")
            git(checkout, "push", "origin", row.branch)
            row.base_sha = base
            row.status = task.status = "review"
            row.checks = [dict(head_sha=row.head_sha, command=project["checks"][0], exit_code=0)]
            payloads.append({"attempt_id": row.id, "head_sha": row.head_sha})
    return path, mirror, base, payloads


def accept(client, project, item):
    return client.post(
        project_path(project) + "/attempts/" + item["attempt_id"] + "/accept",
        json=dict(head_sha=item["head_sha"], reason="Reviewed this exact revision and checks"),
    )


@pytest.mark.parametrize("conflict", [False, True])
def test_recheck_only_on_stale_review_no_automatic_merge(
    client, settings, project, repository, worker, tmp_path, conflict
):
    path, mirror, base, (left, right) = parallel_reviews(client, project, settings, tmp_path, conflict)
    root = project_path(project)
    endpoint = path + "/recheck"
    assert client.post(endpoint, json={**right, "base_sha": base}).status_code == 409
    assert accept(client, project, left).status_code == 200
    assert accept(client, project, right).status_code == 422
    assert client.get(path).json()["mirror_sha"] == left["head_sha"]
    data = {**right, "base_sha": left["head_sha"]}
    peer = member(client)
    client.put(root + "/members/alice", json={"role": "operator"}).raise_for_status()
    assert peer.post(endpoint, json=data).status_code == 403
    assert client.post(endpoint, json={**data, "head_sha": "0" * 40}).status_code == 409
    assert client.post(endpoint, json={**data, "base_sha": base}).status_code == 409
    queued = client.post(endpoint, json=data).raise_for_status().json()
    assert client.post(endpoint, json=data).json()["id"] == queued["id"]
    assert queued["runtime"] == "checks" and not queued["agent_profile"]
    row = finish(worker, client, root, queued)
    assert row["base_sha"] == left["head_sha"] and row["source_sha"] == right["head_sha"]
    assert resolve(mirror, "main") == left["head_sha"] and resolve(repository, "main") == base
    assert client.get(path).json()["items"][3]["status"] == "backlog"
    if conflict:
        assert row["status"] == "failed" and not row["checks"]
        assert client.get(root + "/conflicts").json()
        attempt = root + "/attempts/" + row["id"]
        version = client.get(attempt).json()["command"]["retry_version"]
        assert version
        payload = {"version": version, "idempotency_key": "replace-conflict"}
        assert client.post(attempt + "/retry", json=payload).status_code == 409
        result = (
            client.post(attempt + "/retry", json={**payload, "use_agent": True}).raise_for_status().json()
        )
        assert result["runtime"] == "codex" and result["run_id"] == row["run_id"]
        assert result["task_id"] == row["task_id"] and not result["source_sha"]
        return
    assert row["status"] == "review", row["error"]
    assert row["head_sha"] not in (row["base_sha"], row["source_sha"])
    assert row["checks"][0]["head_sha"] == row["head_sha"] and row["checks"][0]["exit_code"] == 0
    assert not row["native_session"]
    assert accept(client, project, right).status_code == 409
    for i in range(2):
        assert git(mirror, "show", row["head_sha"] + f":step{i}.txt") == f"branch {i}"
    assert accept(client, project, {"attempt_id": row["id"], "head_sha": row["head_sha"]}).status_code == 200
    assert resolve(mirror, "main") == row["head_sha"] and resolve(repository, "main") == base


@pytest.mark.parametrize("workflow", ["verified", "adaptive"])
def test_parallel_recheck_keeps_both_changes_and_requires_new_tester(client, project, worker, workflow):
    from test_verification import implement, verify

    run, path, body = proposed(client, project, workers=2, workflow=workflow)
    client.post(path + "/approve", json=body).raise_for_status()
    with worker.sessions.begin() as db:
        implement(db, worker, text="first", filename="first.txt")
        implement(db, worker, text="second", filename="second.txt")
        one, two = verify(db, worker), verify(db, worker)
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        assert one.base_sha == two.base_sha == resolve(mirror, "main")

    def revision(a):
        return {"attempt_id": a.id, "head_sha": a.head_sha}

    accept(client, project, revision(one)).raise_for_status()
    assert accept(client, project, revision(two)).status_code == 409
    body = {**revision(two), "base_sha": one.head_sha}
    assert client.post(path + "/recheck", json=body).status_code == 409
    body["verify"] = True
    queued = client.post(path + "/recheck", json=body).raise_for_status().json()
    assert queued["runtime"] == "checks" and queued["independent_qa"]
    assert client.post(path + "/recheck", json=body).json()["id"] == queued["id"]
    merged = finish(worker, client, project_path(project), queued)
    assert merged["status"] == "tested", merged["error"]
    assert resolve(mirror, "main") == one.head_sha
    assert (
        accept(client, project, dict(attempt_id=merged["id"], head_sha=merged["head_sha"])).status_code == 409
    )
    with worker.sessions.begin() as db:
        review = verify(db, worker)
        assert review.flow["source_id"] == merged["id"]
        assert review.head_sha == merged["head_sha"]
        assert git(mirror, "show", review.head_sha + ":first.txt") == "first"
        assert git(mirror, "show", review.head_sha + ":second.txt") == "second"
    if workflow == "verified":
        url = project_path(project) + "/attempts/" + review.id + "/reject"
        revised = (
            client.post(
                url, json=dict(head_sha=review.head_sha, reason="Also test import errors", revision=True)
            )
            .raise_for_status()
            .json()
        )
        assert revised["runtime"] == "codex" and revised["agent_role"] == "main"
        assert revised["flow"]["head_sha"] == review.head_sha
    else:
        accept(client, project, revision(review)).raise_for_status()
        assert resolve(mirror, "main") == review.head_sha
