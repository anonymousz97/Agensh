import hashlib

import pytest

from agensh_factory.gitops import conflict_check, git, resolve


def snapshot(path):
    return {
        f.relative_to(path).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in path.rglob("*")
        if f.is_file()
    }


def commit(repo, subject):
    git(repo, "add", "--all")
    git(repo, "commit", "-qm", subject)
    return resolve(repo, "HEAD")


def heads(repo, path, base, left, right):
    (repo / path).write_bytes(base)
    commit(repo, "common")
    git(repo, "checkout", "-qb", "left")
    (repo / path).write_bytes(left)
    a = commit(repo, "left")
    git(repo, "checkout", "-qb", "right", "main")
    (repo / path).write_bytes(right)
    b = commit(repo, "right")
    return a, b


@pytest.mark.parametrize("name", ["scratch.txt", "line\nbreak.txt", "ảnh thể hiện.txt"])
def test_overlap_is_clean_merge_and_never_creates_objects_in_input(repository, name):
    text = b"one\ntwo\nthree\nfour\nfive\n"
    left, right = heads(
        repository, name, text, text.replace(b"one", b"changed"), text.replace(b"five", b"last")
    )
    (repository / "README.md").write_text("operator edit\n")
    (repository / "untracked").write_text("mine")
    before = snapshot(repository)
    result = conflict_check(repository, left, right)
    assert result["status"] == "overlap" and result["files"] == [name]
    assert result["merge_clean"] and result["error"] is None
    assert snapshot(repository) == before
    assert resolve(repository, "HEAD") == right


def test_isolation_excludes_custom_merge_driver_and_keeps_binary_paths(repository, tmp_path):
    marker = tmp_path / "executed"
    git(repository, "config", "merge.project.driver", f"touch {marker}")
    (repository / ".gitattributes").write_text("*.bin merge=project\n")
    name = "a\tb.bin"
    left, right = heads(repository, name, b"zero\x00", b"one\x00", b"two\x00")
    before = snapshot(repository)
    result = conflict_check(repository, left, right)
    assert not marker.exists()
    assert result["status"] == "confirmed" and not result["merge_clean"]
    assert result["files"] == [name]
    assert snapshot(repository) == before


def test_rename_rename_receives_unmerged_paths(repository):
    git(repository, "checkout", "-qb", "left")
    git(repository, "mv", "README.md", "first.md")
    left = commit(repository, "rename one")
    git(repository, "checkout", "-qb", "right", "main")
    git(repository, "mv", "README.md", "second.md")
    right = commit(repository, "rename two")
    result = conflict_check(repository, left, right)
    assert result["status"] == "confirmed" and not result["merge_clean"]
    assert {"first.md", "second.md"} <= set(result["files"])


def test_unrelated_history_is_execution_error_not_merge_conflict(repository):
    left = resolve(repository, "HEAD")
    git(repository, "checkout", "--orphan", "other")
    right = commit(repository, "unrelated")
    result = conflict_check(repository, left, right)
    assert result["status"] == "git_error" and result["error"]
    assert result["merge_clean"] is None and not result["files"]
