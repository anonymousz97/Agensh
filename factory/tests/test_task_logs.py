import os
import time

import pytest
from conftest import dispatch, task
from process_host import until
from test_artifacts import make_item
from test_auth import member

from agensh_factory.evidence import excerpt, index
from agensh_factory.models import Artifact, Attempt, Event, Run, Task
from agensh_factory.runner import Runner


def test_owner_log_history_scopes_pages_and_live_updates(client, project, repository):
    key, _ = make_item(client, project)
    other, _ = make_item(client, project)
    pid = project["id"]
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, key)
        root = f"/api/projects/{pid}/tasks/{row.task_id}/logs"
        run = Run(project_id=pid, name="Original run", runtime="checks", checks=[])
        db.add(run)
        db.flush()
        earlier = Attempt(
            project_id=pid,
            task_id=row.task_id,
            run_id=run.id,
            runtime="checks",
            status="failed",
            idempotency_key="prior",
            created_at=row.created_at - 1,
        )
        db.add(earlier)
        db.flush()
        previous = earlier.id
        for n in range(115):
            db.add(
                Event(
                    project_id=pid,
                    attempt_id=key,
                    kind="acp.tool.begin",
                    actor="runner",
                    detail={"seq": n + 1, "kind": "other", "rawInput": "DONT_SHOW", "title": "DONT_SHOW"},
                    created_at=row.created_at + 10,
                )
            )
        db.add(
            Event(
                project_id=pid,
                attempt_id=previous,
                kind="session.end",
                actor="runner",
                detail={"reason": "token=DONT_SHOW"},
            )
        )
    page = client.get(root, params={"limit": 1})
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    data = page.json()
    assert data["items"][0]["id"] == key and data["next_cursor"]
    assert "DONT_SHOW" not in page.text and "checks" not in data["items"][0]
    second = client.get(root, params={"cursor": data["next_cursor"]}).json()
    assert second["items"][0]["id"] == previous and second["items"][0]["run_name"] == "Original run"
    assert second["next_cursor"] is None
    endpoint = root + "/" + key
    first = client.get(endpoint)
    assert first.status_code == 200 and "DONT_SHOW" not in first.text
    events = first.json()
    assert events["attempt_id"] == key and events["task_id"] == data["task_id"]
    assert events["next_cursor"] and 0 < len(events["items"]) <= 100
    with client.app.state.sessions.begin() as db:
        db.add(
            Event(
                project_id=pid,
                attempt_id=key,
                kind="session.end",
                actor="runner",
                detail={"status": "accepted", "rawOutput": "DONT_SHOW"},
                created_at=time.time() + 1000,
            )
        )
    newer = client.get(endpoint)
    assert newer.json()["items"][0]["kind"] == "session.end" and "DONT_SHOW" not in newer.text
    cursor = events["next_cursor"]
    assert client.get(root, params={"cursor": cursor}).status_code == 422
    assert client.get(root + "/" + previous, params={"cursor": cursor}).status_code == 422
    assert "DONT_SHOW" not in client.get(root + "/" + previous).text
    items = []
    while True:
        items.extend(events["items"])
        if not events["next_cursor"]:
            break
        response = client.get(endpoint, params={"cursor": events["next_cursor"]})
        assert response.status_code == 200 and "DONT_SHOW" not in response.text
        events = response.json()
    assert len({e["id"] for e in items}) == len(items)
    assert sorted(e["seq"] for e in items if e["kind"] == "acp.tool.begin") == list(range(1, 116))
    assert client.get(root + "/" + other).status_code == 404
    assert client.get(endpoint, params={"limit": 101}).status_code == 422
    assert client.get(endpoint, params={"cursor": cursor + "x"}).status_code == 422
    external = client.post("/api/projects", json={"name": "external", "repository": str(repository)}).json()
    assert client.get(endpoint.replace(pid, external["id"])).status_code == 404
    peer = member(client)
    for role in ["viewer", "operator", "owner", "viewer"]:
        assert client.put(f"/api/projects/{pid}/members/alice", json={"role": role}).status_code == 200
        for path in (root, endpoint):
            assert peer.get(path).status_code == (200 if role == "owner" else 403)


def test_task_without_attempts(client, project):
    with client.app.state.sessions.begin() as db:
        t = Task(project_id=project["id"], title="not yet dispatched", criteria="later")
        db.add(t)
        db.flush()
        path = f"/api/projects/{t.project_id}/tasks/{t.id}/logs"
    response = client.get(path)
    assert response.status_code == 200 and response.json()["items"] == []


@pytest.fixture
def long_check(client, settings, project):
    key, path = make_item(client, project)
    raw = (
        "first visible line\nAuthorization: Bearer DONT_SHOW\n"
        + "unchanged\n" * 1100
        + "-----BEGIN OPENSSH PRIVATE KEY-----\nDONT_SHOW\n-----END OPENSSH PRIVATE KEY-----\nlast line"
    )
    folder = settings.data / "attempts" / key
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "check-0.log"
    source.write_text(raw)
    source.chmod(0o600)
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, key)
        row.checks = [{**row.checks[0], "output": excerpt(raw)}]
        index(db, row, agent_text="summary only")
        endpoint = f"/api/projects/{project['id']}/tasks/{row.task_id}/logs/{key}/checks/"
    proof = client.get(path + "/evidence").json()
    return source, endpoint, proof["checks"][0]["id"], proof["agent"]["id"]


def test_detailed_check_is_redacted_scoped_and_falls_back_to_verified_excerpt(client, project, long_check):
    source, endpoint, artifact, agent = long_check
    url = endpoint + artifact
    result = client.get(url)
    assert result.status_code == 200
    data = result.json()
    assert data["scope"] == "filtered" and data["artifact_id"] == artifact
    assert data["text"].startswith("first visible line") and data["text"].endswith("last line")
    assert "DONT_SHOW" not in result.text and "private" not in result.text.lower()
    assert client.get(endpoint + agent).status_code == 404
    peer = member(client)
    assert (
        client.put(f"/api/projects/{project['id']}/members/alice", json={"role": "operator"}).status_code
        == 200
    )
    assert peer.get(url).status_code == 403
    source.write_text("unrelated")
    result = client.get(url)
    assert result.json()["scope"] == "excerpt" and "unrelated" not in result.text
    source.unlink()
    assert client.get(url).json()["scope"] == "excerpt"
    with client.app.state.sessions.begin() as db:
        db.get(Artifact, artifact).expired_at = time.time()
    assert client.get(url).status_code == 410


@pytest.mark.parametrize("kind", ["link", "parent", "fifo", "hardlink", "oversize", "stale", "corrupt"])
def test_unsafe_or_stale_check_never_returns_extra_content(client, long_check, kind):
    source, endpoint, artifact, _ = long_check
    other = source.parent / "other"
    if kind == "parent":
        old = source.parent
        real = old.rename(old.with_name("moved"))
        old.symlink_to(real, target_is_directory=True)
    elif kind == "link":
        source.rename(other)
        source.symlink_to(other)
    elif kind == "hardlink":
        os.link(source, other)
    elif kind == "fifo":
        source.unlink()
        os.mkfifo(source)
    elif kind == "oversize":
        source.write_text("first visible line\n" + "x" * 1050000 + source.read_text())
    else:
        with client.app.state.sessions.begin() as db:
            obj = db.get(Artifact, artifact)
            if kind == "stale":
                obj.head_sha = "b" * 40
            else:
                obj.digest = "0" * 64
    result = client.get(endpoint + artifact)
    assert result.status_code == (410 if kind == "corrupt" else 200)
    assert "first visible line" not in result.text and "DONT_SHOW" not in result.text
    if kind != "corrupt":
        assert result.json()["scope"] == "excerpt"


def test_changed_check_with_same_suffix_is_not_expanded(client, long_check):
    source, endpoint, artifact, _ = long_check
    changed = source.read_text().replace("first visible line", "unreviewed prefix")
    source.write_text(changed)
    future = time.time() + 5
    os.utime(source, (future, future))
    result = client.get(endpoint + artifact)
    assert result.status_code == 200 and result.json()["scope"] == "excerpt"
    assert "unreviewed prefix" not in result.text


def test_log_refuses_another_artifact_and_redacts_secrets_in_events(client, project, long_check):
    _, endpoint, _, _ = long_check
    other, path = make_item(client, project)
    with client.app.state.sessions.begin() as db:
        index(db, db.get(Attempt, other))
        db.add(
            Event(
                project_id=project["id"],
                attempt_id=endpoint.split("/")[-3],
                actor="worker",
                kind="acp.tool.begin",
                detail={"kind": "sk-DoNotReturnThisToken", "rawInput": "DONT_SHOW"},
            )
        )
    other_report = client.get(path + "/evidence").json()["checks"][0]
    assert client.get(endpoint + other_report["id"]).status_code == 404
    result = client.get(endpoint.removesuffix("/checks/"))
    assert (
        result.status_code == 200
        and "DONT_SHOW" not in result.text
        and "DoNotReturnThisToken" not in result.text
    )


@pytest.mark.parametrize("exit_code", [0, 1])
def test_worker_publishes_filtered_live_and_expanded_check_output(
    settings, client, project, tmp_path, monkeypatch, exit_code
):
    release = tmp_path / "allow-check-to-finish"
    secret = "known-environment-value-for-log-test"
    monkeypatch.setenv("FIXTURE_CHECK_PASSWORD", secret)
    program = (
        "import os,sys,time\nfrom pathlib import Path\n"
        "print('started', flush=True)\n"
        "print(os.environ['FIXTURE_CHECK_PASSWORD'], flush=True)\n"
        "print('Authorization: Bearer never-store-test-header', end='', flush=True)\n"
        f"while not Path({str(release)!r}).exists(): time.sleep(0.02)\n"
        "print()\n"
        "print('filler ' * 800)\nprint('middle marker')\n"
        "print('filler ' * 800)\nprint('AssertionError: check diagnostic')\n"
        f"sys.exit({exit_code})\n"
    )
    root = "/api/projects/" + project["id"]
    client.put(root + "/checks", json={"checks": [["python3", "-c", program]]}).raise_for_status()
    item = task(client, project)
    attempt = dispatch(client, project, item).raise_for_status().json()["id"]
    attempt_url = f"{root}/attempts/{attempt}"
    log_url = f"{root}/tasks/{item['id']}/logs/{attempt}"
    path = settings.data / "attempts" / attempt / "check-0.log"
    worker = Runner(settings)
    try:
        worker.tick()
        (future,) = worker.futures
        try:
            until(lambda: path.is_file() and "[redacted]" in path.read_text())
            assert path.read_text() == "started\n[redacted]\n"
            check = client.get(log_url + "/activity").raise_for_status().json()["check"]
            assert check["output"] == "started\n[redacted]"
            assert not future.done()
        finally:
            release.touch()
        future.result(timeout=10)
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()

    row = client.get(attempt_url).raise_for_status().json()
    assert row["status"] == ("failed" if exit_code else "review")
    [check] = client.get(attempt_url + "/evidence").raise_for_status().json()["checks"]
    assert check["head_sha"] == row["head_sha"] and check["exit_code"] == exit_code
    artifact = client.get(attempt_url + "/evidence/" + check["id"]).raise_for_status().json()
    assert len(artifact["text"]) <= 4000 and "AssertionError: check diagnostic" in artifact["text"]
    detail = client.get(log_url + "/checks/" + check["id"]).raise_for_status().json()
    assert detail["scope"] == "filtered" and len(detail["text"]) > 11000
    assert "middle marker" in detail["text"] and detail["text"].startswith("started\n[redacted]\n")
    for value in (path.read_text(), artifact["text"], detail["text"]):
        assert secret not in value and "never-store-test-header" not in value
