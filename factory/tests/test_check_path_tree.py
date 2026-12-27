import json
import subprocess
from pathlib import Path

import pytest

from agensh_factory import check_path_tree, git_read
from agensh_factory.check_path_tree import observe_paths
from agensh_factory.check_quality import explicit_paths
from agensh_factory.gitops import git


@pytest.fixture
def mirror_history(repository, tmp_path):
    suite = repository / "tests"
    suite.mkdir()
    (suite / "removed.py").write_text("pass\n")
    (suite / "kept.py").write_text("pass\n")
    (repository / "link").symlink_to("tests", target_is_directory=True)
    git(repository, "add", ".")
    gitlink = git(repository, "rev-parse", "HEAD")
    git(repository, "update-index", "--add", "--cacheinfo", f"160000,{gitlink},submodule")
    git(repository, "commit", "-qm", "Add test paths")
    before = git(repository, "rev-parse", "HEAD")
    git(repository, "rm", "-q", "tests/removed.py")
    git(repository, "commit", "-qm", "Remove one test")
    after = git(repository, "rev-parse", "HEAD")
    mirror = tmp_path / "mirror.git"
    git(repository, "clone", "--bare", "--local", str(repository), str(mirror))
    return mirror, before, after


def test_observes_each_sha_in_a_bare_mirror(mirror_history):
    mirror, before, after = mirror_history
    expected = {
        "tests": "present",
        "tests/removed.py": "present",
        "tests/kept.py": "present",
        "tests/absent/deeper.py": "missing",
    }
    assert observe_paths(mirror, before, expected) == expected
    assert observe_paths(mirror, after, expected) == {**expected, "tests/removed.py": "missing"}


def test_pytest_dot_observes_the_commit_root(mirror_history):
    mirror, sha, _ = mirror_history
    paths, _ = explicit_paths(["pytest", "."])
    assert observe_paths(mirror, sha, paths) == {".": "present"}
    assert observe_paths(mirror, "f" * len(sha), paths) == {".": "unverified"}


def test_unverified_entries_and_revisions(mirror_history):
    mirror, before, _ = mirror_history
    paths = ["link", "link/kept.py", "submodule", "submodule/test.py", "tests/kept.py/child"]
    assert observe_paths(mirror, before, paths) == dict.fromkeys(paths, "unverified")
    for sha in (None, "HEAD", before[:12], "f" * len(before), git(mirror, "rev-parse", "HEAD^{tree}")):
        assert observe_paths(mirror, sha, ["tests/kept.py"]) == {"tests/kept.py": "unverified"}
    assert observe_paths(mirror.parent / "source", before, ["tests"]) == {"tests": "unverified"}


def test_requires_full_sha_even_when_hex_ref_resolves(tmp_path):
    git(tmp_path, "init", "-q", "--bare", "--object-format=sha256")
    tree = git(tmp_path, "hash-object", "-w", "-t", "tree", "/dev/null")
    sha = git(
        tmp_path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@localhost",
        "commit-tree",
        tree,
        "-m",
        "Empty",
    )
    ref = "1" * 40
    git(tmp_path, "update-ref", f"refs/heads/{ref}", sha)
    assert git(tmp_path, "rev-parse", "--verify", ref) == sha
    assert observe_paths(tmp_path, ref, ["test.py"]) == {"test.py": "unverified"}
    assert observe_paths(tmp_path, sha, ["test.py"]) == {"test.py": "missing"}


def test_blob_sha_does_not_unpack_blob(mirror_history, monkeypatch):
    mirror, before, _ = mirror_history
    blob = git(mirror, "rev-parse", f"{before}:tests/kept.py")
    git(mirror, "repack", "-ad", "--window=0")
    trace = mirror.parent / "pack-access.log"
    bounded = git_read.bounded

    def trace_pack_access(repo, *args, env, **kwargs):
        return bounded(repo, *args, env={**env, "GIT_TRACE_PACK_ACCESS": str(trace)}, **kwargs)

    monkeypatch.setattr(check_path_tree, "bounded", trace_pack_access)
    assert observe_paths(mirror, blob, ["tests/kept.py"]) == {"tests/kept.py": "unverified"}
    assert not trace.exists()

    assert git(mirror, "cat-file", "blob", blob, extra_env={"GIT_TRACE_PACK_ACCESS": str(trace)}) == "pass"
    assert trace.stat().st_size > 0


def test_root_tree_pointing_to_a_packed_blob_is_unverified(mirror_history, monkeypatch):
    mirror, before, _ = mirror_history
    blob = git(mirror, "rev-parse", f"{before}:tests/kept.py")
    git(mirror, "repack", "-ad", "--window=0")
    commit = mirror.parent / "malformed-commit"
    commit.write_text(
        f"tree {blob}\n"
        "author Test <test@localhost> 1 +0000\n"
        "committer Test <test@localhost> 1 +0000\n"
        "\nInvalid root tree\n",
        encoding="ascii",
    )
    sha = git(mirror, "hash-object", "-w", "-t", "commit", str(commit))
    trace = mirror.parent / "pack-access.log"
    bounded = git_read.bounded

    def trace_pack_access(repo, *args, env, **kwargs):
        return bounded(repo, *args, env={**env, "GIT_TRACE_PACK_ACCESS": str(trace)}, **kwargs)

    monkeypatch.setattr(check_path_tree, "bounded", trace_pack_access)
    paths = [".", "tests/kept.py", "absent"]
    assert observe_paths(mirror, sha, paths) == dict.fromkeys(paths, "unverified")
    assert not trace.exists()

    assert git(mirror, "cat-file", "blob", blob, extra_env={"GIT_TRACE_PACK_ACCESS": str(trace)}) == "pass"
    assert trace.stat().st_size > 0


def test_subtrees_with_wrong_object_types_are_unverified(mirror_history, monkeypatch):
    mirror, before, _ = mirror_history
    blob = git(mirror, "rev-parse", f"{before}:README.md")
    git(mirror, "repack", "-ad", "--window=0")
    tree_file = mirror.parent / "malformed-tree"
    tree_file.write_bytes(
        b"40000 fake-blob\0" + bytes.fromhex(blob) + b"40000 fake-commit\0" + bytes.fromhex(before)
    )
    tree = git(mirror, "hash-object", "-w", "-t", "tree", str(tree_file))
    sha = git(
        mirror,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@localhost",
        "commit-tree",
        tree,
        "-m",
        "Tree entries with inconsistent object types",
    )

    trace = mirror.parent / "pack-access.log"
    bounded = git_read.bounded
    calls = []

    def record(repo, *args, env, **kwargs):
        calls.append((args[1], kwargs["stdin"]))
        return bounded(repo, *args, env={**env, "GIT_TRACE_PACK_ACCESS": str(trace)}, **kwargs)

    monkeypatch.setattr(check_path_tree, "bounded", record)
    assert observe_paths(
        mirror,
        sha,
        [
            "fake-commit/README.md",
            "fake-commit/absent",
            "fake-blob/child",
            "fake-commit",
            "fake-blob",
            "absent",
        ],
    ) == {
        "fake-commit/README.md": "unverified",
        "fake-commit/absent": "unverified",
        "fake-blob/child": "unverified",
        "fake-commit": "unverified",
        "fake-blob": "unverified",
        "absent": "missing",
    }
    assert calls == [
        ("cat-file", f"{sha}\n".encode()),
        ("cat-file", b""),
        ("cat-file", f"{tree}\n".encode()),
        ("ls-tree", b""),
        ("cat-file", f"{before}\n".encode()),
        ("cat-file", f"{blob}\n".encode()),
    ]
    assert not trace.exists()


def test_observation_only_reads_commit_and_tree_metadata(mirror_history, monkeypatch):
    mirror, before, _ = mirror_history
    root = git(mirror, "rev-parse", f"{before}^{{tree}}")
    subtree = git(mirror, "rev-parse", f"{before}:tests")
    calls = []
    popen = subprocess.Popen

    def capture(argv, **kwargs):
        calls.append((argv, kwargs["env"]))
        return popen(argv, **kwargs)

    monkeypatch.setattr(git_read.subprocess, "Popen", capture)
    paths = [".", "tests/removed.py", "tests/kept.py", "tests/absent.py", "absent/child"]
    assert list(observe_paths(mirror, before, paths).values()) == [
        "present",
        "present",
        "present",
        "missing",
        "missing",
    ]
    assert len(calls) == 6
    prefix = [
        "git",
        "--no-pager",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "protocol.ext.allow=never",
        "-c",
        "core.fsmonitor=false",
        "-C",
        str(mirror),
        "--git-dir=.",
    ]
    actual = [argv[len(prefix) :] for argv, _ in calls]
    assert actual == [
        ["cat-file", "--batch-check=%(objectname) %(objecttype)"],
        ["cat-file", "commit", before],
        ["cat-file", "--batch-check=%(objectname) %(objecttype)"],
        ["ls-tree", "-z", "--full-tree", root, "--"],
        ["cat-file", "--batch-check=%(objectname) %(objecttype)"],
        ["ls-tree", "-z", "--full-tree", subtree, "--"],
    ]
    for argv, env in calls:
        assert argv[: len(prefix)] == prefix
        assert env["GIT_NO_LAZY_FETCH"] == "1"
        assert env["GIT_ALLOW_PROTOCOL"] == ""
        assert env["GIT_NO_REPLACE_OBJECTS"] == "1"


def test_missing_subtree_leaves_other_results_available(mirror_history):
    mirror, before, _ = mirror_history
    tree = git(mirror, "rev-parse", f"{before}:tests")
    loose_object = Path(mirror, "objects", tree[:2], tree[2:])
    loose_object.unlink()
    assert observe_paths(mirror, before, ["tests", "tests/kept.py", "absent"]) == {
        "tests": "unverified",
        "tests/kept.py": "unverified",
        "absent": "missing",
    }


def test_missing_objects_do_not_start_lazy_fetch(mirror_history, monkeypatch):
    mirror, before, _ = mirror_history
    tree = git(mirror, "rev-parse", f"{before}:tests")
    (mirror / "objects" / tree[:2] / tree[2:]).unlink()
    git(mirror, "config", "core.repositoryformatversion", "1")
    git(mirror, "config", "extensions.partialClone", "origin")
    git(mirror, "config", "remote.origin.promisor", "true")
    git(mirror, "config", "remote.origin.url", str(mirror.parent / "offline.git"))
    trace = mirror.parent / "git-trace.jsonl"
    bounded = git_read.bounded

    def simulate_legacy_git(repo, *args, env, **kwargs):
        env = {**env, "GIT_NO_LAZY_FETCH": "0", "GIT_TRACE2_EVENT": str(trace)}
        return bounded(repo, *args, env=env, **kwargs)

    monkeypatch.setattr(check_path_tree, "bounded", simulate_legacy_git)
    assert observe_paths(mirror, "f" * len(before), ["tests"]) == {"tests": "unverified"}
    assert observe_paths(mirror, before, ["tests/kept.py", "absent"]) == {
        "tests/kept.py": "unverified",
        "absent": "missing",
    }
    events = [json.loads(line) for line in trace.read_text().splitlines()]
    assert [event["name"] for event in events if event["event"] == "cmd_name"] == [
        "cat-file",
        "cat-file",
        "cat-file",
        "cat-file",
        "ls-tree",
        "cat-file",
    ]
    assert not any(event["event"] == "child_start" for event in events)


@pytest.mark.parametrize("limit", ["processes", "bytes", "deadline", "timeout"])
def test_observation_budgets_are_shared(mirror_history, monkeypatch, limit):
    mirror, before, _ = mirror_history
    commit_metadata_size = len(f"{before} commit\n")
    output_sizes = []
    calls = []
    clock = 100
    bounded = git_read.bounded

    def record(repo, *args, **kwargs):
        nonlocal clock
        calls.append(kwargs)
        if len(calls) == 5 and limit == "timeout":
            raise git_read.GitError("Git observation timed out")
        result = bounded(repo, *args, **kwargs)
        output_sizes.append(len(result[0]))
        clock += 0.25
        return result

    monkeypatch.setattr(check_path_tree, "monotonic", lambda: clock)
    monkeypatch.setattr(check_path_tree, "bounded", record)
    if limit == "processes":
        monkeypatch.setattr(check_path_tree, "_MAX_PROCESSES", 4)
    elif limit == "bytes":
        # Allow the initial four reads and one byte of subtree metadata.
        commit_size = int(git(mirror, "cat-file", "-s", before))
        root_metadata_size = len(f"{before} tree\n")
        root_listing_size = len(git(mirror, "ls-tree", "--full-tree", before)) + 1
        monkeypatch.setattr(
            check_path_tree,
            "_MAX_BYTES",
            commit_metadata_size + commit_size + root_metadata_size + root_listing_size + 1,
        )
    elif limit == "deadline":
        monkeypatch.setattr(check_path_tree, "_TIMEOUT", 1)

    assert observe_paths(mirror, before, ["absent", "tests", "tests/kept.py", "tests/removed.py"]) == {
        "absent": "missing",
        "tests": "unverified",
        "tests/kept.py": "unverified",
        "tests/removed.py": "unverified",
    }
    assert len(calls) == (4 if limit in ("processes", "deadline") else 5)
    for index, call in enumerate(calls):
        assert call["timeout"] == calls[0]["timeout"] - 0.25 * index
        assert call["limit"] == calls[0]["limit"] - sum(output_sizes[:index])
