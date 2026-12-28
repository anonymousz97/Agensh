"""Delivery patches come only from validated Git objects at the reviewed revision."""

import hashlib
import io
import json
import zipfile

import pytest
from conftest import dispatch, task
from test_auth import member
from test_delivery import base, execute
from test_github_delivery import candidate as github_candidate
from test_github_delivery import host as host
from test_github_delivery import refresh
from test_github_delivery import start as github_start
from test_github_workflows import agent as agent
from test_github_workflows import step
from test_integration import request, reviewer
from test_provider_availability import sample
from test_runs import dispatch_run
from test_verification import implement, verify
from test_verification import worker as worker

from agensh_factory import delivery_artifact
from agensh_factory.gitops import git, resolve
from agensh_factory.models import Attempt, Delivery, Event


def sync(client, project, worker, repository):
    old = resolve(repository, "HEAD")
    git(repository, "add", "-A")
    git(repository, "commit", "-qm", "delivery fixture")
    head = resolve(repository, "HEAD")
    body = dict(base_sha=old, source_sha=head, idempotency_key="artifact-" + head[:10])
    attempt = client.post(base(project) + "/sync", json=body).raise_for_status().json()
    execute(worker)
    url = base(project) + "/attempts/" + attempt["id"]
    row = client.get(url).raise_for_status().json()
    assert row["status"] == "review", row["error"]
    return url + "/artifact", dict(base_sha=old, head_sha=head)


@pytest.fixture
def candidate(client, project, worker, repository):
    (repository / "README.md").write_text("Changed\r\n")
    (repository / "tệp thử.html").write_text("<script>throw new Error('not executable')</script>\n")
    return sync(client, project, worker, repository)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def test_review_archive_round_trips_git_tree_and_has_stable_verified_contents(
    client, project, worker, repository, candidate, tmp_path
):
    url, pins = candidate
    # Preview and export must never fall back to the source checkout or the worker clone.
    (repository / "README.md").write_text("do not include local edits")
    report = client.get(url, params=pins).raise_for_status().json()
    assert report["project_id"] == project["id"] and report["status"] == "review"
    assert report["head_sha"] == pins["head_sha"] and report["base_sha"] == pins["base_sha"]
    assert report["excluded"] == {}
    assert [f["status"] for f in report["files"]] == ["modified", "added"]
    page = report["files"][1]
    preview = client.get(url + "/files/" + page["id"], params=pins).raise_for_status()
    assert preview.headers["content-type"] == "application/json"
    assert preview.json()["text"] == (repository / page["path"]).read_text()
    assert preview.json()["file"] == page and "+<script>" in preview.json()["patch"]
    assert page["sha256"] == digest(preview.json()["text"].encode())
    payload = dict(**pins, sha256=report["download"]["sha256"])
    downloaded = client.post(url + "/download", json=payload).raise_for_status()
    assert downloaded.headers["content-type"] == "application/zip"
    assert downloaded.headers["content-disposition"].startswith("attachment;")
    assert downloaded.headers["cache-control"] == "no-store"
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert digest(downloaded.content) == downloaded.headers["x-artifact-sha256"] == payload["sha256"]
    assert client.post(url + "/download", json=payload).content == downloaded.content
    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
        assert set(archive.namelist()) == {"manifest.json", "changes.patch", "SHA256SUMS"}
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["files"] == report["files"] and manifest["head_sha"] == pins["head_sha"]
        assert manifest["attempt_id"] == report["attempt_id"]
        for line in archive.read("SHA256SUMS").decode().splitlines():
            sha, name = line.split()
            assert digest(archive.read(name)) == sha
        patch = tmp_path / "changes.patch"
        patch.write_bytes(archive.read("changes.patch"))
    clean = tmp_path / "clean"
    git(tmp_path, "clone", "--no-local", "--no-checkout", str(repository), str(clean))
    git(clean, "read-tree", pins["base_sha"])
    git(clean, "apply", "--cached", str(patch))
    assert git(clean, "write-tree") == git(clean, "rev-parse", pins["head_sha"] + "^{tree}")
    assert "local edits" in (repository / "README.md").read_text()
    with worker.sessions() as db:
        exports = db.query(Event).filter_by(kind="delivery.artifact_exported").all()
        assert len(exports) == 2
        assert all(e.detail["sha256"] == payload["sha256"] and e.actor == "operator" for e in exports)
        assert "README" not in str(exports[0].detail)
    assert client.get(base(project) + "/progress").json()["accepted"] == 0


def test_permission_revocation_scope_and_all_read_pins(client, project, candidate, repository):
    url, pins = candidate
    report = client.get(url, params=pins).raise_for_status().json()
    preview = url + "/files/" + report["files"][0]["id"]
    payload = {**pins, "sha256": report["download"]["sha256"]}
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    assert client.get(url.replace(project["id"], other["id"]), params=pins).status_code == 404
    assert client.get(url).status_code == 422
    assert client.get(url + "/files/README.md", params=pins).status_code == 404
    assert client.get(url + "/files/" + "0" * 32, params=pins).status_code == 404
    for key in ("base_sha", "head_sha"):
        assert client.get(url, params={**pins, key: "a" * 40}).status_code == 409
        assert client.get(preview, params={**pins, key: "HEAD~1"}).status_code == 409
        assert client.post(url + "/download", json={**payload, key: "a" * 40}).status_code == 409
    assert client.post(url + "/download", json={**payload, "sha256": "0" * 64}).status_code == 409
    assert client.post(url + "/download", json={**payload, "path": ".git/config"}).status_code == 422
    peer = member(client)
    grant = base(project) + "/members/alice"
    client.put(grant, json={"role": "owner"}).raise_for_status()
    assert peer.get(url, params=pins).status_code == 200
    for role in ("operator", "viewer"):
        client.put(grant, json={"role": role}).raise_for_status()
        assert peer.get(url, params=pins).status_code == 403
        assert peer.get(preview, params=pins).status_code == 403
        assert peer.post(url + "/download", json=payload).status_code == 403


def test_review_digest_expires_on_acceptance_but_historical_head_remains_exportable(
    client, project, worker, repository, candidate
):
    url, pins = candidate
    response = client.get(url, params=pins)
    assert response.status_code == 200, response.text
    old = response.json()
    (repository / "README.md").write_text("Changed\r\n")
    result = client.post(
        url.removesuffix("/artifact") + "/accept",
        json=dict(head_sha=pins["head_sha"], reason="Read the exact patch"),
    )
    assert result.status_code == 200, result.text
    (repository / "README.md").unlink()
    current, revisions = sync(client, project, worker, repository)
    deletion = client.get(current, params=revisions).raise_for_status().json()["files"][0]
    preview = client.get(current + "/files/" + deletion["id"], params=revisions).json()
    assert deletion["status"] == "deleted" and preview["text"] == "Changed\r\n"
    client.post(
        current.removesuffix("/artifact") + "/accept",
        json=dict(head_sha=revisions["head_sha"], reason="Confirm removal"),
    ).raise_for_status()
    assert (
        client.post(url + "/download", json={**pins, "sha256": old["download"]["sha256"]}).status_code == 409
    )
    new = client.get(url, params=pins).raise_for_status().json()
    assert new["status"] == "accepted" and new["files"] == old["files"]
    assert (
        client.post(url + "/download", json={**pins, "sha256": new["download"]["sha256"]}).status_code == 200
    )
    with worker.sessions.begin() as db:
        row = db.get(Attempt, old["attempt_id"])
        checks = row.checks
        row.checks = [{**checks[0], "command": "invalid"}]
    assert client.get(url, params=pins).status_code == 409
    with worker.sessions.begin() as db:
        row = db.get(Attempt, old["attempt_id"])
        row.checks, row.review = checks, {**row.review, "base_sha": "a" * 40}
    assert client.get(url, params=pins).status_code == 409


def test_independent_review_and_history_recheck_both_sessions_and_receipts(client, project, worker):
    root = base(project)
    item = task(client, project, agent={"role": "developer"})
    with worker.sessions.begin() as db:
        sample(db)
    initial = dict(
        version=item["version"], runtime="codex", independent_qa=True, idempotency_key="artifact-qa"
    )
    client.post(root + "/tasks/" + item["id"] + "/dispatch", json=initial).raise_for_status()
    with worker.sessions.begin() as db:
        author = implement(db, worker)
    with worker.sessions.begin() as db:
        qa = verify(db, worker)
    url = root + "/attempts/" + qa.id + "/artifact"
    pins = dict(base_sha=qa.base_sha, head_sha=qa.head_sha)

    def check_access(report, expected):
        preview = url + "/files/" + report["files"][0]["id"]
        payload = dict(**pins, sha256=report["download"]["sha256"])
        assert client.get(url, params=pins).status_code == expected
        assert client.get(preview, params=pins).status_code == expected
        assert client.post(url + "/download", json=payload).status_code == expected

    review = client.get(url, params=pins).raise_for_status().json()
    check_access(review, 200)
    with worker.sessions.begin() as db:
        db.get(Attempt, author.id).checks = []
    check_access(review, 409)
    with worker.sessions.begin() as db:
        db.get(Attempt, author.id).checks = author.checks
    repo = worker.settings.data / "projects" / project["id"] / "repository.git"
    git(repo, "update-ref", "refs/heads/" + author.branch, author.base_sha, author.head_sha)
    check_access(review, 409)
    git(repo, "update-ref", "refs/heads/" + author.branch, author.head_sha, author.base_sha)
    decision = dict(head_sha=qa.head_sha, reason="Reviewed the independent evidence")
    client.post(root + "/attempts/" + qa.id + "/accept", json=decision).raise_for_status()
    client.put(root + "/checks", json=dict(checks=[["python3", "-V"]])).raise_for_status()
    accepted = client.get(url, params=pins).raise_for_status().json()
    assert accepted["status"] == "accepted"
    check_access(accepted, 200)
    with worker.sessions.begin() as db:
        current = db.get(Attempt, qa.id)
        current.independent_qa, current.flow = False, None
    check_access(accepted, 409)
    with worker.sessions.begin() as db:
        db.get(Attempt, qa.id).independent_qa = True
        db.get(Attempt, qa.id).flow = {**qa.flow, "verdict": "fail"}
    check_access(accepted, 409)
    with worker.sessions.begin() as db:
        db.get(Attempt, qa.id).flow = qa.flow
        db.get(Attempt, author.id).native_session = qa.native_session
    check_access(accepted, 409)
    with worker.sessions.begin() as db:
        db.get(Attempt, author.id).native_session = author.native_session
        db.get(Attempt, author.id).checks = ["invalid"]
    check_access(accepted, 409)


def test_verified_pr_requires_isolated_ci_for_the_author_and_tester(client, project, agent, host):
    from test_learning import propose

    peer = reviewer(client, project)
    run = github_start(client, project, agent, runtime="codex", workflow="verified")
    item = task(client, project, agent={"role": "developer"})
    author = dispatch_run(client, project, run, item).raise_for_status().json()
    step(agent)
    step(agent)
    agent.tick()
    [qa] = [row for row in client.get(base(project) + "/attempts").json() if row["status"] == "review"]
    assert qa["agent_role"] == "tester" and qa["flow"]["source_id"] == author["id"]
    url = base(project) + "/attempts/" + qa["id"] + "/artifact"
    pins = dict(base_sha=qa["base_sha"], head_sha=qa["head_sha"])
    report = client.get(url, params=pins).raise_for_status().json()
    assert report["status"] == "review" and report["download"]
    request(peer, project, qa, qa["head_sha"]).raise_for_status()
    agent.tick()
    host.green()
    host.merge()
    assert refresh(peer, project, agent, qa)["status"] == "accepted"
    report = client.get(url, params=pins).raise_for_status().json()
    assert report["status"] == "accepted"
    payload = dict(**pins, sha256=report["download"]["sha256"])
    client.post(url + "/download", json=payload).raise_for_status()
    propose(peer, project, qa).raise_for_status()
    with agent.sessions.begin() as db:
        tester = db.get(Attempt, qa["id"])
        original = tester.flow
        tester.independent_qa, tester.flow = False, None
    assert client.get(url, params=pins).status_code == 409
    assert propose(peer, project, qa).status_code == 409
    with agent.sessions.begin() as db:
        tester = db.get(Attempt, qa["id"])
        tester.independent_qa, tester.flow = True, original
        db.get(Delivery, author["id"]).base_checks = []
    assert client.get(url, params=pins).status_code == 409
    assert client.post(url + "/download", json=payload).status_code == 409
    assert propose(peer, project, qa).status_code == 409


def test_unchanged_candidate_has_no_archive(client, project, worker):
    row = dispatch(client, project, task(client, project)).raise_for_status().json()
    execute(worker)
    url = base(project) + "/attempts/" + row["id"]
    item = client.get(url).raise_for_status().json()
    assert item["status"] == "review" and item["head_sha"] == item["base_sha"]
    pins = dict(base_sha=item["base_sha"], head_sha=item["head_sha"])
    report = client.get(url + "/artifact", params=pins).raise_for_status().json()
    assert report["download"] is None and not report["excluded"] and not report["files"]
    payload = dict(**pins, sha256="0" * 64)
    assert client.post(url + "/artifact/download", json=payload).status_code == 409


def test_unsafe_changes_are_never_returned_and_block_partial_downloads(
    client, project, repository, worker, monkeypatch
):
    monkeypatch.setenv("FACTORY_TEST_SECRET", "NEVER-EXPOSE-ENV-VALUE")
    for name, value in [
        ("safe.md", b"safe text\n"),
        (".env.local", b"NEVER-EXPOSE-env"),
        ("id_rsa", b"NEVER-EXPOSE-key"),
        ("sample.py", b"token=NEVER-EXPOSE-token"),
        ("access.txt", b"NEVER-EXPOSE-ENV-VALUE"),
        ("worker.log", b"NEVER-EXPOSE-log"),
        ("data.bin", b"\x00NEVER-EXPOSE-binary"),
        ("large.txt", b"NEVER-EXPOSE-large" + b"x" * 262144),
        ("remote.txt", b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 1024\n"),
        ("file:ads", b"NEVER-EXPOSE-stream"),
    ]:
        (repository / name).write_bytes(value)
    (repository / "link.txt").symlink_to("/etc/passwd")
    url, pins = sync(client, project, worker, repository)
    response = client.get(url, params=pins).raise_for_status()
    result = response.json()
    assert [f["path"] for f in result["files"]] == ["safe.md"]
    assert result["download"] is None and sum(result["excluded"].values()) == 10
    assert "NEVER-EXPOSE" not in response.text and ".env.local" not in response.text
    assert "remote.txt" not in response.text and "/etc/passwd" not in response.text
    preview = client.get(url + "/files/" + result["files"][0]["id"], params=pins).raise_for_status()
    assert preview.json()["text"] == "safe text\n" and "NEVER-EXPOSE" not in preview.text
    assert client.post(url + "/download", json={**pins, "sha256": "0" * 64}).status_code == 409


def test_removed_secrets_are_also_unsafe(client, repository, worker):
    (repository / "README.md").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nNEVER-EXPOSE\n")
    (repository / "old.json").write_text('{"password_hash":"NEVER-EXPOSE"}')
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "old key")
    project = (
        client.post(
            "/api/projects", json=dict(name="Secret", repository=str(repository), checks=[["python3", "-V"]])
        )
        .raise_for_status()
        .json()
    )
    (repository / "README.md").write_text("public text")
    (repository / "old.json").unlink()
    (repository / "new.json").write_text('{"signing_key":"NEVER-EXPOSE"}')
    (repository / "copy").write_text(worker.settings.signing_key)
    (repository / "operator.json").write_text("NEVER-EXPOSE")
    url, pins = sync(client, project, worker, repository)
    response = client.get(url, params=pins).raise_for_status()
    result = response.json()
    assert not result["files"] and result["excluded"] == {"sensitive": 4, "path": 1}
    assert worker.settings.signing_key not in response.text
    assert result["download"] is None


def test_directory_replaced_by_file_cannot_expose_private_descendant_in_preview(client, repository, worker):
    folder = repository / "docs"
    folder.mkdir()
    (folder / ".env").write_text("NEVER-EXPOSE-HIDDEN-FILE\n")
    git(repository, "add", "docs")
    git(repository, "commit", "-qm", "initial directory")
    project = (
        client.post(
            "/api/projects", json=dict(name="Tree", repository=str(repository), checks=[["python3", "-V"]])
        )
        .raise_for_status()
        .json()
    )
    (folder / ".env").unlink()
    folder.rmdir()
    folder.write_text("safe replacement\n")
    url, pins = sync(client, project, worker, repository)
    manifest = client.get(url, params=pins).raise_for_status().json()
    assert manifest["download"] is None
    [item] = manifest["files"]
    preview = client.get(url + "/files/" + item["id"], params=pins).raise_for_status()
    assert "safe replacement" in preview.text
    assert "NEVER-EXPOSE" not in preview.text and ".env" not in preview.text


def test_recheck_after_ref_receipt_or_status_changed(client, project, worker, candidate):
    url, pins = candidate
    report = client.get(url, params=pins).raise_for_status().json()
    key = report["attempt_id"]
    payload = {**pins, "sha256": report["download"]["sha256"]}
    with worker.sessions.begin() as db:
        row = db.get(Attempt, key)
        checks = row.checks
        row.checks = [{**checks[0], "exit_code": 1}]
    assert client.post(url + "/download", json=payload).status_code == 409
    with worker.sessions.begin() as db:
        row = db.get(Attempt, key)
        row.checks, row.status = checks, "rejected"
    assert client.get(url, params=pins).status_code == 409
    with worker.sessions.begin() as db:
        db.get(Attempt, key).status = "review"
    repo = worker.settings.data / "projects" / project["id"] / "repository.git"
    git(repo, "update-ref", "refs/heads/factory/" + key, pins["base_sha"])
    assert client.get(url, params=pins).status_code == 409
    assert client.post(url + "/download", json=payload).status_code == 409


def test_held_pr_requires_both_receipts_and_export_never_publishes(client, project, repository, worker, host):
    row = github_candidate(client, project, repository, worker, protected=True)
    url = base(project) + "/attempts/" + row["id"] + "/artifact"
    pins = dict(base_sha=row["base_sha"], head_sha=row["head_sha"])
    report = client.get(url, params=pins).raise_for_status().json()
    assert report["run_id"] == row["run_id"] and report["status"] == "review"
    payload = dict(**pins, sha256=report["download"]["sha256"])
    client.post(url + "/download", json=payload).raise_for_status()
    assert not host.pushes
    with worker.sessions.begin() as db:
        ticket = db.get(Delivery, row["id"])
        assert ticket.state == "review" and not ticket.decision
        ticket.base_checks = []
    assert client.get(url, params=pins).status_code == 409
    assert client.post(url + "/download", json=payload).status_code == 409
    assert not host.pushes


def test_bounded_inputs_and_malformed_receipts_fail_closed(client, candidate, worker, monkeypatch):
    url, pins = candidate
    report = client.get(url, params=pins).raise_for_status().json()
    for key in ("MAX_PATHS", "MAX_TOTAL", "MAX_PATCH"):
        with monkeypatch.context() as m:
            m.setattr(delivery_artifact, key, 1)
            assert client.get(url, params=pins).status_code == 409
    with worker.sessions.begin() as db:
        db.get(Attempt, report["attempt_id"]).checks = ["invalid"]
    assert client.get(url, params=pins).status_code == 409


def test_private_portable_paths_and_lfs_and_private_keys():
    for path in (
        ".git/config",
        "．git/config",
        "git~1/hook",
        ".gitmodules",
        "logs/transcript.txt",
        "worker.log.2026-12-28",
        "events.ndjson",
        "activity/agent.stdout",
        "operator.json",
        "auth.json",
        "local/Tokens.json",
        "operator.json.bak",
        ".env.production",
        "../bad",
        "/root",
        "x//y",
        "C:/path",
        "x\\bad",
        "x. ",
        "x\u202e.txt",
        "COm1.txt",
        "token=DO-NOT-SHARE",
        "x\udc89",
    ):
        assert not delivery_artifact.canonical(path)
    for marker in (b"git-lfs.github.com", b"hawser.github.com"):
        assert delivery_artifact.unsafe_content(b"version https://" + marker + b"/spec/v1") == "lfs"
    assert delivery_artifact.unsafe_content(b"-----BEGIN PGP PRIVATE KEY BLOCK-----") == "sensitive"
