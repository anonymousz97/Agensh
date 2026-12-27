from pathlib import Path
from types import SimpleNamespace

import pytest

from agensh_factory.gitops import GitError, git, mirror_path
from agensh_factory.source_comparison import compare

UNKNOWN = dict(state="unknown", ahead=None, behind=None, common_sha=None)


def relation(state, ahead, behind, common_sha):
    return dict(state=state, ahead=ahead, behind=behind, common_sha=common_sha)


def commit(repo, message):
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@localhost",
        "commit",
        "--allow-empty",
        "-qm",
        message,
    )
    return git(repo, "rev-parse", "HEAD")


def clone(repo, path, *options):
    path.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "clone", "-q", "--no-local", *options, "--", str(repo), str(path))


def track(repo, sha):
    git(repo, "remote", "add", "delivery", "https://example.invalid/private")
    git(repo, "config", "remote.delivery.fetch", "+refs/heads/release/*:refs/remotes/delivery/snapshots/*")
    git(repo, "config", "branch.main.remote", "delivery")
    git(repo, "config", "branch.main.merge", "refs/heads/release/stable")
    git(repo, "update-ref", "refs/remotes/delivery/snapshots/stable", sha)


@pytest.fixture
def comparison_project(tmp_path, repository):
    settings = SimpleNamespace(data=tmp_path / "state", repository_root=tmp_path)
    project = SimpleNamespace(id="sample", repository=str(repository.resolve()), base_branch="main")
    mirror = mirror_path(settings, project)
    clone(repository, mirror, "--bare")
    return settings, project, mirror


@pytest.mark.parametrize("line_break", ["\n", "\r"])
def test_diverged_in_separate_object_stores_with_linked_worktree(comparison_project, repository, line_break):
    settings, project, mirror = comparison_project
    special_repo = repository.with_name(f'source:"fork"\\path{line_break}line')
    repository.rename(special_repo)
    base = git(special_repo, "rev-parse", "HEAD")
    track(special_repo, base)
    git(special_repo, "branch", "unrelated-checkout")
    git(special_repo, "switch", "-q", "unrelated-checkout")
    worktree = repository.with_name("linked")
    git(special_repo, "worktree", "add", "-q", str(worktree), "main")
    commit(worktree, "Source 1")
    source = commit(worktree, "Source 2")
    git(worktree, "switch", "-q", "--detach", base)
    project.repository = str(worktree.resolve())

    mirror_work = repository.with_name("mirror-work")
    clone(mirror, mirror_work)
    mirror_sha = commit(mirror_work, "Mirror only")
    git(mirror_work, "push", "-q", str(mirror), "main")
    with pytest.raises(GitError):
        git(mirror, "cat-file", "-e", source)
    with pytest.raises(GitError):
        git(worktree, "cat-file", "-e", mirror_sha)

    before = [git(repo, "show-ref") for repo in (mirror, worktree)]
    index = special_repo / ".git" / "worktrees" / worktree.name / "index"
    index_before = index.read_bytes()
    assert compare(settings, project) == {
        "mirror_sha": mirror_sha,
        "source_sha": source,
        "upstream_sha": base,
        "upstream_ref": "refs/remotes/delivery/snapshots/stable",
        "mirror_source": relation("diverged", 1, 2, base),
        "mirror_upstream": relation("ahead", 1, 0, base),
        "source_upstream": relation("ahead", 2, 0, base),
    }
    assert [git(repo, "show-ref") for repo in (mirror, worktree)] == before
    assert git(worktree, "rev-parse", "HEAD") == base
    assert index.read_bytes() == index_before


def test_same_and_behind(comparison_project, repository):
    settings, project, mirror = comparison_project
    base = git(mirror, "rev-parse", "HEAD")
    head = commit(repository, "Source only")
    track(repository, head)

    result = compare(settings, project)
    assert result["mirror_source"] == result["mirror_upstream"] == relation("behind", 0, 1, base)
    assert result["source_upstream"] == relation("same", 0, 0, head)


@pytest.mark.parametrize("missing_source", [False, True])
def test_upstream_ref_preserves_trailing_nbsp(comparison_project, repository, missing_source):
    settings, project, mirror = comparison_project
    base = git(mirror, "rev-parse", "HEAD")
    head = commit(repository, "Upstream only")
    plain_ref = "refs/remotes/delivery/release"
    upstream_ref = plain_ref + "\N{NO-BREAK SPACE}"
    if missing_source:
        git(repository, "switch", "-qc", "other")
        git(repository, "branch", "-D", "main")
    track(repository, base)
    git(repository, "config", "remote.delivery.fetch", f"+refs/heads/release/stable:{upstream_ref}")
    git(repository, "update-ref", plain_ref, base)
    git(repository, "update-ref", upstream_ref, head)

    result = compare(settings, project)
    assert result["upstream_ref"] == upstream_ref
    assert result["upstream_sha"] == head
    assert result["mirror_upstream"] == relation("behind", 0, 1, base)
    assert result["source_upstream"] == (UNKNOWN if missing_source else relation("same", 0, 0, head))


def test_source_path_preserves_trailing_nbsp(comparison_project, repository):
    settings, project, mirror = comparison_project
    base = git(mirror, "rev-parse", "HEAD")
    head = commit(repository, "Source only")
    path = repository.rename(repository.with_name(repository.name + "\N{NO-BREAK SPACE}"))
    project.repository = str(path)

    result = compare(settings, project)
    assert result["source_sha"] == head
    assert result["mirror_source"] == relation("behind", 0, 1, base)


def test_unrelated_complete_histories(comparison_project, repository):
    settings, project, mirror = comparison_project
    base = git(repository, "rev-parse", "HEAD")
    track(repository, base)
    git(repository, "switch", "-q", "--orphan", "new-root")
    root = commit(repository, "Independent history")
    git(repository, "branch", "-f", "main", root)

    result = compare(settings, project)
    assert result["mirror_source"] == relation("unrelated", 1, 1, None)
    assert result["mirror_upstream"] == relation("same", 0, 0, base)
    assert result["source_upstream"] == relation("unrelated", 1, 1, None)


def test_missing_promisor_ancestor_is_unknown_and_offline(comparison_project, repository, monkeypatch):
    settings, project, mirror = comparison_project
    track(repository, git(mirror, "rev-parse", "HEAD"))
    missing = commit(repository, "Will be lost")
    head = commit(repository, "Still present")
    (repository / ".git" / "objects" / missing[:2] / missing[2:]).unlink()
    git(repository, "remote", "add", "promisor", "probe::offline")
    git(repository, "config", "remote.promisor.promisor", "true")
    git(repository, "config", "protocol.probe.allow", "always")
    helper = repository.parent / "git-remote-probe"
    helper.write_text('#!/bin/sh\ntouch "$COMPARE_PROBE"\n')
    helper.chmod(0o700)
    marker = repository.parent / "transport-ran"
    monkeypatch.setenv("COMPARE_PROBE", str(marker))
    monkeypatch.setenv("PATH", str(helper.parent), prepend=":")

    result = compare(settings, project)
    assert result["source_sha"] == head
    assert result["mirror_source"] == result["source_upstream"] == UNKNOWN
    assert not marker.exists()


def test_shallow_history_is_unknown(comparison_project, repository):
    settings, project, mirror = comparison_project
    commit(repository, "Before shallow boundary")
    head = commit(repository, "Shallow tip")
    shallow = repository.with_name("shallow")
    clone(repository, shallow, "--depth=1")
    project.repository = str(shallow.resolve())

    result = compare(settings, project)
    assert result["mirror_sha"] == git(mirror, "rev-parse", "HEAD")
    assert result["source_sha"] == head
    assert result["mirror_source"] == UNKNOWN


def test_missing_tracking_ref_has_no_sha(comparison_project, repository):
    settings, project, _ = comparison_project
    base = git(repository, "rev-parse", "HEAD")
    track(repository, base)
    git(repository, "update-ref", "-d", "refs/remotes/delivery/snapshots/stable")

    result = compare(settings, project)
    assert result["upstream_ref"] == "refs/remotes/delivery/snapshots/stable"
    assert result["upstream_sha"] is None
    assert result["mirror_source"] == relation("same", 0, 0, base)
    assert result["mirror_upstream"] == result["source_upstream"] == UNKNOWN


@pytest.mark.parametrize("symbolic", [False, True], ids=["direct", "symbolic"])
def test_missing_source_branch_preserves_upstream_comparison(comparison_project, repository, symbolic):
    settings, project, mirror = comparison_project
    base = git(mirror, "rev-parse", "refs/heads/main")
    upstream_sha = commit(repository, "Upstream only")
    track(repository, upstream_sha)
    git(repository, "switch", "-qc", "other")
    git(repository, "branch", "-D", "main")
    # Branch deletion removes its config. Restore tracking for the absent branch.
    git(repository, "config", "branch.main.remote", "delivery")
    git(repository, "config", "branch.main.merge", "refs/heads/release/stable")
    upstream_ref = "refs/remotes/delivery/snapshots/stable"
    if symbolic:
        remote_head = "refs/remotes/delivery/HEAD"
        git(repository, "symbolic-ref", remote_head, upstream_ref)
        git(repository, "config", "remote.delivery.fetch", f"+refs/heads/release/stable:{remote_head}")
    assert git(repository, "rev-parse", "--symbolic-full-name", "main@{upstream}") == upstream_ref

    assert compare(settings, project) == {
        "mirror_sha": base,
        "source_sha": None,
        "upstream_sha": upstream_sha,
        "upstream_ref": upstream_ref,
        "mirror_source": UNKNOWN,
        "mirror_upstream": relation("behind", 0, 1, base),
        "source_upstream": UNKNOWN,
    }


def test_missing_branch_is_not_resolved_as_a_tag(comparison_project, repository):
    settings, project, _ = comparison_project
    git(repository, "tag", "refs/heads/main")
    git(repository, "switch", "-qc", "other")
    git(repository, "branch", "-D", "main")

    result = compare(settings, project)
    assert result["source_sha"] is None
    assert result["upstream_ref"] is None
    assert result["mirror_source"] == UNKNOWN


@pytest.mark.parametrize("source_kind", ["remote", "missing", "nested", "outside", "changed"])
def test_unavailable_or_unregistered_source_keeps_mirror(comparison_project, repository, source_kind):
    settings, project, mirror = comparison_project
    if source_kind == "outside":
        settings.repository_root = settings.data
    elif source_kind == "remote":
        project.repository = "https://example.invalid/private.git"
    elif source_kind == "changed":
        new_path = repository.with_name("moved")
        repository.rename(new_path)
        repository.symlink_to(new_path, target_is_directory=True)
    else:
        path = repository / source_kind
        if source_kind == "nested":
            path.mkdir()
        project.repository = str(path)

    assert compare(settings, project) == {
        "mirror_sha": git(mirror, "rev-parse", "HEAD"),
        "source_sha": None,
        "upstream_sha": None,
        "upstream_ref": None,
        "mirror_source": UNKNOWN,
        "mirror_upstream": UNKNOWN,
        "source_upstream": UNKNOWN,
    }


def test_missing_mirror_preserves_source_comparison(comparison_project, repository):
    settings, project, mirror = comparison_project
    base = git(repository, "rev-parse", "HEAD")
    track(repository, base)
    mirror.rename(mirror.with_suffix(".gone"))

    result = compare(settings, project)
    assert result["mirror_sha"] is None
    assert result["mirror_source"] == result["mirror_upstream"] == UNKNOWN
    assert result["source_upstream"] == relation("same", 0, 0, base)


def test_shared_clone_does_not_extend_the_comparison_to_a_third_store(comparison_project, repository):
    settings, project, mirror = comparison_project
    shared = repository.with_name("shared")
    git(repository, "clone", "-q", "--shared", str(repository), str(shared))
    project.repository = str(shared.resolve())

    result = compare(settings, project)
    assert result["mirror_sha"] == git(mirror, "rev-parse", "HEAD")
    assert result["source_sha"] is None
    assert result["mirror_source"] == UNKNOWN


def test_empty_alternates_preserve_both_object_stores(comparison_project, repository):
    settings, project, mirror = comparison_project
    base = git(mirror, "rev-parse", "HEAD")
    source = commit(repository, "Source only")
    for repo in (mirror, repository):
        objects = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects"))
        (objects / "info" / "alternates").touch()

    result = compare(settings, project)
    assert result["mirror_sha"] == base
    assert result["source_sha"] == source
    assert result["mirror_source"] == relation("behind", 0, 1, base)
