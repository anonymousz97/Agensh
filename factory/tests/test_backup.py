"""Private portable dumps include reviewed evidence, never the login database or raw trajectories."""

import json

import pytest
from sqlalchemy import select

from agensh_factory.auth import create_account
from agensh_factory.domain import Rejected
from agensh_factory.gitops import git, resolve
from agensh_factory.models import Account, LoginSession, Membership


def test_portable_backup_excludes_credentials_and_trajectories(
    client, project, settings, tmp_path, repository
):
    from agensh_factory.backup import backup, verify
    from agensh_factory.db import connect

    archive = tmp_path / "portable"
    marker = "SECRET-do-not-archive"
    pid = project["id"]
    with client.app.state.sessions.begin() as db:
        create_account(db, settings, "user", marker)
        db.add(Membership(username="user", project_id=pid, role="operator"))
        secret = db.get(Account, "user").password_hash
        session = db.scalar(select(LoginSession.digest))
    for name in (
        "secrets/owner.json",
        "attempts/foo/acp/transcript.jsonl",
        "runs/foo/owner.json",
        "sources.json",
    ):
        path = settings.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(marker)
    engine, sessions = connect(settings.database_url)
    try:
        manifest = backup(settings, sessions, archive)
    finally:
        engine.dispose()
    assert verify(archive) == manifest
    assert manifest["tables"]["memberships"]["count"] == 1
    assert manifest["tables"]["accounts"]["count"] == 1 and "login_sessions" not in manifest["tables"]
    assert archive.stat().st_mode & 0o077 == 0
    for file in archive.rglob("*"):
        if file.is_file():
            content = file.read_bytes()
            for item in (secret, session, settings.signing_key, settings.password_hash, marker):
                assert item.encode() not in content
            assert file.stat().st_mode & 0o077 == 0
    git(tmp_path, "clone", "--mirror", str(archive / (pid + ".bundle")), "recovered.git")
    assert resolve(tmp_path / "recovered.git", "main") == resolve(repository, "HEAD")
    assert json.loads((archive / "manifest.json").read_text())["schema"]
    with pytest.raises(Rejected):
        backup(settings, sessions, archive)
    assert verify(archive) == manifest


@pytest.mark.parametrize("damage", ["symlink", "bundle", "data", "escape", "schema"])
def test_corrupt_archive_refused_before_restore(client, project, settings, tmp_path, damage):
    from agensh_factory.backup import backup, verify

    root = tmp_path / "archive"
    value = backup(settings, client.app.state.sessions, root)
    pid = project["id"]
    if damage == "symlink":
        (root / "tasks.jsonl").unlink()
        (root / "tasks.jsonl").symlink_to(root / "events.jsonl")
    if damage == "bundle":
        path = root / (pid + ".bundle")
        path.write_bytes(path.read_bytes()[:-5])
    if damage == "data":
        (root / "tasks.jsonl").write_text("{}\n")
    if damage == "escape":
        value["projects"]["../../other"] = value["projects"].pop(pid)
        (root / "manifest.json").write_text(json.dumps(value))
    if damage == "schema":
        value["schema"] = "other"
        (root / "manifest.json").write_text(json.dumps(value))
    with pytest.raises(Rejected):
        verify(root)
