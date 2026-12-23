import hashlib
import time

from conftest import dispatch, task
from test_auth import member

from agensh_factory.models import Attempt


def make_item(client, project):
    data = dispatch(client, project, task(client, project)).json()
    path = f"/api/projects/{project['id']}/attempts/{data['id']}"
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, data["id"])
        row.head_sha = "a" * 40
        row.base_sha = "b" * 40
        row.status = "review"
        row.generation = "agent"
        row.checks = [
            {
                "head_sha": row.head_sha,
                "command": ["python3", "-V"],
                "exit_code": 0,
                "output": """18 passed
Authorization: Bearer DONT_SHOW
{"client_secret": "DONT_SHOW text"}
export OPENAI_API_KEY='DONT_SHOW'
git https://alice:DONT_SHOW@localhost/
-----BEGIN OPENSSH PRIVATE KEY-----
DONT_SHOW
-----END OPENSSH PRIVATE KEY-----
token=DONT_SHOW
safe summary""",
            }
        ]
    return data["id"], path


def test_artifact_manifest_and_owner_only_scoped_read(client, project, repository):
    key, path = make_item(client, project)
    url = path + "/evidence"
    manifest = client.get(url)
    assert manifest.status_code == 200
    assert manifest.json()["checks"][0]["state"] == "missing"
    assert "DONT_SHOW" not in client.get(path).text
    from agensh_factory.evidence import index

    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, key)
        assert index(db, row) == 1
        assert index(db, row) == 0
    [report] = client.get(url).json()["checks"]
    assert report["head_sha"] == "a" * 40 and report["trust"] == "runner" and report["state"] == "available"
    target = url + "/" + report["id"]
    content = client.get(target)
    assert content.status_code == 200 and content.headers["cache-control"] == "no-store"
    body = content.json()["text"]
    assert "DONT_SHOW" not in body and "[redacted]" in body
    assert body.startswith("18 passed") and "safe summary" in body
    assert hashlib.sha256(body.encode()).hexdigest() == report["digest"]
    assert "safe summary" not in client.get(url).text
    peer = member(client)
    assert peer.get(url).status_code == 403
    for role in ("viewer", "operator"):
        client.put(f"/api/projects/{project['id']}/members/alice", json={"role": role}).raise_for_status()
        assert peer.get(url).json()["checks"][0]["state"] == "available"
        assert peer.get(target).status_code == 403
    other = client.post(
        "/api/projects", json={"name": "Other", "repository": str(repository), "checks": [["python3", "-V"]]}
    ).json()
    _, other_path = make_item(client, other)
    for invalid in (
        target.replace(project["id"], other["id"]),
        other_path + "/evidence/" + report["id"],
        url + "/%2e%2e%2facp%2ftranscript.jsonl",
        url + "/failure.json",
    ):
        response = client.get(invalid)
        assert response.status_code in (404, 409, 422) and "safe summary" not in response.text


def test_missing_expired_and_corrupt_evidence_never_falls_back_to_files(client, project, settings):
    key, path = make_item(client, project)
    from agensh_factory.evidence import index
    from agensh_factory.models import Artifact

    url = path + "/evidence"
    folder = settings.data / "attempts" / key
    folder.mkdir(parents=True)
    (folder / "check-0.log").write_text("private output")
    with client.app.state.sessions.begin() as db:
        index(db, db.get(Attempt, key), agent_text="CLAIM: all done")
    report = client.get(url).json()["agent"]
    assert report["trust"] == "agent" and client.get(url + "/" + report["id"]).json()["text"].startswith(
        "CLAIM"
    )
    for state in ("missing", "corrupt", "expired"):
        with client.app.state.sessions.begin() as db:
            artifact = db.get(Artifact, report["id"])
            artifact.text = None if state != "corrupt" else "private output"
            if state == "expired":
                artifact.expired_at = time.time()
            assert index(db, db.get(Attempt, key), agent_text="CLAIM again") == 0
        assert client.get(url).json()["agent"]["state"] == state
        res = client.get(url + "/" + report["id"])
        assert res.status_code == 410 and "private output" not in res.text


def test_old_or_mismatched_check_does_not_attest_latest_revision(client, project):
    key, path = make_item(client, project)
    from agensh_factory.evidence import index

    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, key)
        row.head_sha = "d" * 40
        index(db, row)
    [report] = client.get(path + "/evidence").json()["checks"]
    assert report["trust"] == "stale" and report["head_sha"] == "a" * 40


def test_real_check_log_indexed_once_before_review(client, project, settings):
    from agensh_factory.runner import Runner

    key = dispatch(client, project, task(client, project)).json()["id"]
    path = "/api/projects/" + project["id"] + "/attempts/" + key
    runner = Runner(settings)
    try:
        runner.tick()
        for future in runner.futures:
            future.result(timeout=15)
        [report] = client.get(path + "/evidence").json()["checks"]
        assert report["state"] == "available"
        assert "checked" in client.get(path + "/evidence/" + report["id"]).json()["text"]
        with client.app.state.sessions() as db:
            assert "output" not in db.get(Attempt, key).checks[0]
    finally:
        runner.pool.shutdown()


def test_legacy_indexing_omits_active_assignments_and_never_recreates_expired_text(client, project):
    from agensh_factory.evidence import backfill
    from agensh_factory.models import Artifact

    key, path = make_item(client, project)
    with client.app.state.sessions.begin() as db:
        db.get(Attempt, key).status = "running"
    sessions = client.app.state.sessions
    assert backfill(sessions) == 0
    with sessions.begin() as db:
        db.get(Attempt, key).status = "accepted"
    assert backfill(sessions) == 1
    [report] = client.get(path + "/evidence").json()["checks"]
    with sessions.begin() as db:
        item = db.get(Artifact, report["id"])
        item.text = None
        item.expired_at = time.time()
    assert backfill(sessions) == 0
    assert client.get(path + "/evidence").json()["checks"][0]["state"] == "expired"
