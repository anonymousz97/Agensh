"""Exercise the live owner preview on real clones, edits, Git indexes and a private mirror."""

import os
import time

import pytest
from conftest import dispatch, task
from test_auth import member

from agensh_factory.gitops import git, mirror_path, workspace
from agensh_factory.models import Attempt, Project


@pytest.fixture
def live(client, settings, project):
    t = task(client, project)
    a = dispatch(client, project, t).json()
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, a["id"])
        proj = db.get(Project, project["id"])
        work, base, branch = workspace(settings, proj, row)
        row.workspace = str(work)
        row.base_sha, row.branch = base, branch
        row.generation = "1" * 32
        row.status = "running"
        row.started_at = time.time()
        row.lease_until = time.time() + 90
        row.slot = 1
        mirror = mirror_path(settings, proj)
    url = f"/api/projects/{project['id']}/tasks/{t['id']}/logs/{a['id']}/activity"
    return work, mirror, base, url


def listed(client, url):
    r = client.get(url + "/changes")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    return r.json(), {f["path"]: f for f in r.json()["files"]}


def detail(client, url, entry):
    r = client.get(url + "/changes/" + entry["id"])
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert r.json()["file_id"] == entry["id"]
    return r.json()


def test_live_scoped_git_preview_without_checkout_writes(client, live, settings, repository):
    work, mirror, base, url = live
    payload, files = listed(client, url)
    assert payload["source"] == "live" and payload["base_sha"] == base and not files
    (work / "README.md").write_text("staged\n")
    git(work, "add", "README.md")
    (work / "README.md").write_text("new version\n")
    (work / ".gitignore").write_text("ignored/*\n")
    (work / "ignored").mkdir()
    (work / "ignored/private").write_text("ignored info")
    (work / "thư mục").mkdir()
    added = "thư mục/hello [1].py"
    (work / added).write_text("print(42)\n")
    index = work / ".git/index"
    original = index.read_bytes(), index.stat().st_mtime_ns
    payload, files = listed(client, url)
    assert set(files) == {".gitignore", "README.md", added}
    assert payload["attempt_id"] == work.parent.name and payload["task_id"] in url
    assert files["README.md"]["status"] == "modified" and files[added]["status"] == "added"
    diff = detail(client, url, files["README.md"])
    assert "-baseline" in diff["patch"] and "+new version" in diff["patch"]
    assert diff["source"] == "live" and diff["added"] == diff["deleted"] == 1
    assert "+print(42)" in detail(client, url, files[added])["patch"]
    assert original == (index.read_bytes(), index.stat().st_mtime_ns)
    assert git(work, "rev-parse", "HEAD") == git(mirror, "rev-parse", "main") == base
    assert not git(repository, "status", "--porcelain")
    (work / "README.md").unlink()
    payload, files = listed(client, url)
    assert files["README.md"]["status"] == "deleted"
    assert "-baseline" in detail(client, url, files["README.md"])["patch"]
    assert client.get(url + "/changes/README.md").status_code == 404
    assert client.get(url + "/changes/" + "0" * 32).status_code == 404
    (work / added).unlink()
    assert client.get(url + "/changes/" + files[added]["id"]).status_code == 404


def test_pinned_preview_ignores_post_delivery_edits(client, live):
    work, mirror, base, url = live
    (work / "README.md").write_text("delivered\n")
    git(work, "add", "README.md")
    git(work, "commit", "-m", "Change")
    head = git(work, "rev-parse", "HEAD")
    git(work, "push", str(mirror), "HEAD:refs/heads/submission")
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, work.parent.name)
        row.status = "review"
        row.head_sha = head
    (work / "README.md").write_text("unreviewed\n")
    (work / "untracked").touch()
    payload, files = listed(client, url)
    assert payload["source"] == "revision" and payload["base_sha"] == base and payload["head_sha"] == head
    assert set(files) == {"README.md"}
    diff = detail(client, url, files["README.md"])
    assert "+delivered" in diff["patch"] and "unreviewed" not in diff["patch"]
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, work.parent.name)
        row.status = "failed"
        row.head_sha = None
    payload, files = listed(client, url)
    assert payload["source"] == "unavailable" and not files


def test_do_not_disclose_local_secrets_or_unsafe_files(client, live, tmp_path):
    work, _, _, url = live
    secret = tmp_path / "private"
    secret.write_text("NEVER_PUBLISH")
    (work / ".env.prod").write_text("NEVER_PUBLISH")
    (work / "credentials.json").write_text("NEVER_PUBLISH")
    (work / ".ssh").mkdir()
    (work / ".ssh/id_ed25519").write_text("NEVER_PUBLISH")
    (work / "alias").symlink_to(secret)
    os.link(secret, work / "hardlink")
    (work / "key.pem").write_text("NEVER_PUBLISH")
    (work / "README.md").write_text(
        "public\nAuthorization: Bearer NEVER_PUBLISH\n-----BEGIN OPENSSH PRIVATE KEY-----\nNEVER_PUBLISH\n-----END OPENSSH PRIVATE KEY-----\nend\n"
    )
    (work / "data.bin").write_bytes(b"\0NEVER_PUBLISH")
    (work / "large").write_bytes(b"a" * 1100000)
    payload, files = listed(client, url)
    assert payload["hidden"] >= 3 and not {
        ".env.prod",
        "credentials.json",
        ".ssh/id_ed25519",
        "key.pem",
    } & set(files)
    for name, entry in files.items():
        body = detail(client, url, entry)
        assert "NEVER_PUBLISH" not in str(body)
        if name == "README.md":
            assert body["redacted"] and "public" in body["patch"] and "+end" in body["patch"]
        else:
            assert not body["patch"] and body["reason"]
    assert "README.md" in files


def test_permissions_generation_and_retired_checkout(client, live, project, repository):
    work, _, _, url = live
    (work / "README.md").write_text("change")
    _, files = listed(client, url)
    targets = [url, url + "/changes", url + "/changes/" + files["README.md"]["id"]]
    other = task(client, project)
    outsider = client.post("/api/projects", json={"name": "unrelated", "repository": str(repository)}).json()
    for target in targets:
        assert client.get(target.replace(url.split("/")[5], other["id"])).status_code == 404
        assert client.get(target.replace(project["id"], outsider["id"])).status_code == 404
    peer = member(client)
    for role in ["viewer", "operator", "owner", "viewer"]:
        client.put(f"/api/projects/{project['id']}/members/alice", json={"role": role}).raise_for_status()
        for target in targets:
            assert peer.get(target).status_code == (200 if role == "owner" else 403)
    real = work.rename(work.parent / "elsewhere")
    work.symlink_to(real, target_is_directory=True)
    assert listed(client, url)[0]["source"] == "unavailable"
    work.unlink()
    real.rename(work)
    with client.app.state.sessions.begin() as db:
        db.get(Attempt, work.parent.name).lease_until = time.time() - 30
    assert listed(client, url)[0]["source"] == "unavailable"


def test_git_driver_config_and_links_do_not_execute(client, live, tmp_path):
    work, _, _, url = live
    tripwire = tmp_path / "unexpected"
    git(work, "config", "filter.marker.clean", f"touch {tripwire}; cat")
    git(work, "config", "diff.test.textconv", f"touch {tripwire}; cat")
    git(work, "config", "core.fsmonitor", f"touch {tripwire}")
    (work / ".gitattributes").write_text("README.md filter=marker diff=test\n")
    (work / "README.md").write_text("updated\n")
    _, files = listed(client, url)
    assert "+updated" in detail(client, url, files["README.md"])["patch"]
    assert not tripwire.exists()


def test_binary_truncation_and_non_text_fallback(client, live):
    work, _, _, url = live
    (work / "binary").write_bytes(b"\x00hi")
    (work / "oversized").write_text("abcdef\n" * 32000)
    (work / "bad\nname").write_text("not listed")
    (work / "likely.txt").write_text(
        "top\n-----BEGIN PRIVATE KEY-----\n"
        + "SENSITIVE_DATA\n" * 7000
        + "-----END PRIVATE KEY-----\nbottom\n"
    )
    meta, files = listed(client, url)
    assert meta["hidden"] == 1
    assert detail(client, url, files["binary"])["reason"] == "binary"
    patch = detail(client, url, files["oversized"])
    assert patch["truncated"] and len(patch["patch"].encode()) <= 150000
    text = detail(client, url, files["likely.txt"])
    assert text["redacted"] and "SENSITIVE_DATA" not in text["patch"] and "+bottom" in text["patch"]


def test_too_many_paths_are_bounded_in_all_views(client, live):
    work, _, _, url = live
    for i in range(260):
        (work / f"example-{i}").touch()
    meta, files = listed(client, url)
    assert meta["truncated"] and len(files) == 250
    assert detail(client, url, next(iter(files.values())))["reason"] == "empty"
