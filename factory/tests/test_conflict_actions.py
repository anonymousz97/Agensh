import pytest
from test_auth import member
from test_git_and_usage import make_conflict

from agensh_factory.conflict_jobs import advance
from agensh_factory.gitops import git, resolve


@pytest.fixture
def scenario(client, repository, settings):
    make_conflict(repository)
    project = client.post("/api/projects", json={"name": "Review", "repository": str(repository)}).json()
    root = f"/api/projects/{project['id']}"
    url = root + "/conflicts"
    reply = client.post(url, json={"base": "left", "head": "right"})
    assert reply.status_code == 202
    advance(client.app.state.sessions, settings)
    [row] = client.get(url).json()
    assert row["status"] == "confirmed"
    return root, url, row, settings.data / "projects" / project["id"] / "repository.git"


def test_recheck_resolves_only_after_verified_new_merge(client, scenario, repository, settings):
    root, url, row, mirror = scenario
    endpoint = url + "/" + row["id"] + "/recheck"
    sessions = client.app.state.sessions
    assert client.post(endpoint, json={"version": row["version"], "status": "resolved"}).status_code == 422
    assert client.post(endpoint + "/resolve", json={}).status_code in (404, 405)
    same = {"version": row["version"], "idempotency_key": "same-head"}
    command = client.post(endpoint, json=same)
    assert command.status_code == 202
    assert command.json()["recheck_of"] == row["id"]
    assert client.post(endpoint, json=same).json()["id"] == command.json()["id"]
    assert client.post(endpoint, json={**same, "idempotency_key": "collision"}).status_code == 409
    advance(sessions, settings)
    assert not client.get(url + "/page?status=resolved").json()["items"]
    # Record a real merge resolution in a new checkout and push only to this test mirror.
    git(repository, "merge", "-s", "ours", "--no-edit", "left")
    git(repository, "push", str(mirror), "right")
    rows = client.get(url + "/page?status=confirmed").json()["items"]
    prior = next(x for x in rows if x["id"] == row["id"])
    assert prior["stale"] and not prior["resolution_id"]
    data = {
        "version": prior["version"],
        "idempotency_key": "new-head",
        "expected_head": resolve(repository, "right"),
        "expected_base": prior["base_sha"],
    }
    fresh = client.post(endpoint, json=data)
    assert fresh.status_code == 202 and fresh.json()["status"] == "queued"
    assert not client.get(url + "/page?status=resolved").json()["items"]
    advance(sessions, settings)
    [resolved] = client.get(url + "/page?status=resolved").json()["items"]
    assert resolved["resolution_id"] == fresh.json()["id"]
    assert resolved["resolution"]["head_sha"] == data["expected_head"]
    assert not resolved["resolution"]["stale"]
    assert client.post(endpoint, json=data).json()["id"] == resolved["resolution_id"]
    assert client.post(endpoint, json={**data, "idempotency_key": "repeat-new"}).status_code == 409
    git(mirror, "update-ref", "refs/heads/right", prior["head_sha"])
    [historical] = client.get(url + "/page?status=resolved").json()["items"]
    assert historical["resolution"]["stale"]


def test_owner_access_version_and_scoped_pages(client, scenario, repository):
    root, url, row, _ = scenario
    endpoint = url + "/" + row["id"] + "/owner"
    peer = member(client)
    data = {"version": row["version"], "username": "alice"}
    assert client.put(endpoint, json=data).status_code == 409
    grant = root + "/members/alice"
    client.put(grant, json={"role": "viewer"}).raise_for_status()
    assert peer.put(endpoint, json=data).status_code == 403
    assert peer.get(url + "/owners").status_code == 403
    assert client.put(endpoint, json=data).status_code == 409
    client.put(grant, json={"role": "operator"}).raise_for_status()
    assert client.get(url + "/owners").json() == ["operator", "alice"]
    assigned = client.put(endpoint, json=data)
    assert assigned.status_code == 200 and assigned.json()["owner"] == "alice"
    assert client.put(endpoint, json=data).status_code == 409
    assert (
        peer.put(endpoint, json={"username": "operator", "version": assigned.json()["version"]}).status_code
        == 403
    )
    assert peer.get(url + "/page?owner=alice").json()["items"][0]["id"] == row["id"]
    assert (
        peer.post(
            url + "/" + row["id"] + "/recheck",
            json={"version": assigned.json()["version"], "idempotency_key": "peer-recheck"},
        ).status_code
        == 202
    )
    page = peer.get(url + "/page?limit=1").json()
    assert page["next_cursor"]
    assert len(peer.get(url + "/page", params={"cursor": page["next_cursor"]}).json()["items"]) == 1
    assert (
        peer.get(url + "/page", params={"cursor": page["next_cursor"], "owner": "alice"}).status_code == 422
    )
    other = client.post("/api/projects", json={"name": "other", "repository": str(repository)}).json()
    outside = "/api/projects/" + other["id"] + "/conflicts"
    assert client.get(outside + "/page", params={"cursor": page["next_cursor"]}).status_code == 422
    assert client.put(outside + "/" + row["id"] + "/owner", json=data).status_code == 409
    client.delete(grant).raise_for_status()
    assert peer.get(url + "/page").status_code == 403


def test_recheck_of_unrelated_replacement_cannot_launder_a_clean_result(client, scenario, settings):
    _, url, row, _ = scenario
    job = client.post(
        url + "/" + row["id"] + "/recheck",
        json={"version": row["version"], "idempotency_key": "wrong-repair", "replacement_head": "main"},
    )
    assert job.status_code == 202
    advance(client.app.state.sessions, settings)
    failed = client.get(url).json()[0]
    assert failed["status"] == "git_error"
    second = client.post(
        url + "/" + failed["id"] + "/recheck",
        json={"version": failed["version"], "idempotency_key": "retry-wrong"},
    )
    assert second.status_code == 202
    advance(client.app.state.sessions, settings)
    assert client.get(url).json()[0]["status"] == "git_error"
    assert client.get(url + "/page?status=resolved").json()["items"] == []


def test_summary_survives_missing_mirror(client, scenario):
    _, url, _, mirror = scenario
    summary = client.get(url + "/summary")
    assert summary.status_code == 200
    report = summary.json()
    assert report["counts"] == {"confirmed": 1} and report["open"] == 1
    assert {"left", "right", "main"} == set(report["refs"])
    assert set(client.get(url + "/summary?search=right").json()["refs"]) == {"right"}
    mirror.rename(mirror.parent / "moved.git")
    report = client.get(url + "/summary").json()
    assert report["refs"] is None and report["open"] == 1
    [previous] = client.get(url + "/page").json()["items"]
    assert previous["stale"] is None and previous["status"] == "confirmed"


def test_plan_conflict_key_cannot_be_occupied_by_an_unrelated_check(client, scenario):
    _, url, _, _ = scenario
    for prefix in ("parallel:", "PARALLEL:"):
        payload = dict(base="left", head="right", idempotency_key=prefix + "c" * 32)
        assert client.post(url, json=payload).status_code == 409
    assert len(client.get(url).json()) == 1
