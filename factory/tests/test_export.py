import sys

import pytest

from agensh_factory import cli, gitops
from agensh_factory.gitops import GitError, git, mirror_path, resolve
from agensh_factory.models import Project


def export(monkeypatch, settings, project_id, destination):
    monkeypatch.setattr(cli.Settings, "load", lambda: settings)
    monkeypatch.setattr(sys, "argv", ["factory", "export", project_id, str(destination)])
    cli.main()


def test_export_only_integrated_history(client, repository, settings, tmp_path, monkeypatch):
    git(repository, "branch", "release/stable")
    git(repository, "switch", "-c", "factory/rejected")
    (repository / "private.txt").write_text("failed task")
    git(repository, "add", "private.txt")
    git(repository, "commit", "-qm", "Rejected")
    rejected = resolve(repository, "HEAD")
    git(repository, "tag", "rejected")
    response = client.post(
        "/api/projects",
        json={"name": "Export", "repository": str(repository), "base_branch": "release/stable"},
    )
    assert response.status_code == 201, response.text
    project_id = response.json()["id"]
    with client.app.state.sessions() as db:
        mirror = mirror_path(settings, db.get(Project, project_id))
    branch = "refs/heads/release/stable"
    accepted = git(mirror, "commit-tree", "main^{tree}", "-p", "main", "-m", "Accepted")
    git(mirror, "update-ref", branch, accepted)
    git(mirror, "tag", "internal", accepted)
    git(mirror, "symbolic-ref", "HEAD", "refs/heads/factory/rejected")
    refs = git(mirror, "show-ref")

    destination = tmp_path / "delivery" / "checkout"
    export(monkeypatch, settings, project_id, destination)

    assert git(destination, "symbolic-ref", "HEAD") == branch
    assert resolve(destination, "HEAD") == accepted
    assert git(destination, "rev-list", "HEAD") == git(mirror, "rev-list", branch)
    assert git(destination, "status", "--porcelain") == ""
    assert git(destination, "show-ref") == f"{accepted} {branch}"
    assert git(destination, "remote") == ""
    with pytest.raises(GitError):
        git(destination, "cat-file", "-e", rejected)
    for path in (destination / ".git").rglob("*"):
        if path.is_file():
            assert str(mirror).encode() not in path.read_bytes(), path
    assert git(mirror, "show-ref") == refs
    assert resolve(mirror, "HEAD") == resolve(repository, "HEAD") == rejected


@pytest.mark.parametrize("kind", ["directory", "file", "symlink", "dangling"])
def test_export_refuses_existing_destination(project, settings, tmp_path, monkeypatch, capsys, kind):
    destination = tmp_path / "existing"
    if kind == "directory":
        destination.mkdir()
    elif kind == "file":
        destination.write_text("keep")
    else:
        target = tmp_path / "target"
        if kind == "symlink":
            target.mkdir()
        destination.symlink_to(target)

    def unexpected_git(*args, **kwargs):
        pytest.fail("Existing destinations must be refused before invoking Git")

    monkeypatch.setattr(gitops, "git", unexpected_git)
    with pytest.raises(SystemExit) as error:
        export(monkeypatch, settings, project["id"], destination)
    assert error.value.code == 2
    assert "already exists" in capsys.readouterr().err
