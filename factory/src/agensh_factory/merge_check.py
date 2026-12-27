"""Simulate a merge in a private object store. Inputs provide only Git objects."""

import os
import tempfile
from pathlib import Path

from .git_read import SHA, bounded, read
from .gitops import GitError

MAX_FILES = 200


def _paths(raw):
    paths = sorted(set(p for p in raw if p))
    return [p.decode("utf-8", "replace") for p in paths[:MAX_FILES]], len(paths)


def _overlap(repo, left, right):
    ancestor = read(repo, "merge-base", left, right).decode().strip()
    if not SHA.fullmatch(ancestor):
        raise GitError("Common ancestor unavailable")
    if ancestor in (left, right):
        return [], 0

    def files(sha):
        data = read(
            repo,
            "diff",
            "--name-only",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            "-z",
            ancestor,
            sha,
            "--",
            limit=4 * 1024 * 1024,
        )
        return set(data.split(b"\x00"))

    return _paths(files(left) & files(right))


def merge_tree(repo, left, right):
    data, _, code = bounded(
        repo,
        "merge-tree",
        "--write-tree",
        "--name-only",
        "--no-messages",
        "-z",
        left,
        right,
        limit=4 * 1024 * 1024,
        timeout=45,
    )
    tree, *paths = data.split(b"\x00")
    if code not in (0, 1) or not SHA.fullmatch(tree.decode("ascii")):
        raise GitError("Git could not compute a merge tree")
    conflicts = {p for p in paths if p}
    if bool(conflicts) != bool(code):
        raise GitError("Unexpected unmerged paths from Git")
    return tree.decode("ascii"), conflicts


def _check(repo, left, right):
    _, conflicts = merge_tree(repo, left, right)
    if conflicts:
        files, count = _paths(conflicts)
        return "confirmed", files, count
    files, count = _overlap(repo, left, right)
    return ("overlap" if files else "clean"), files, count


def simulate(repository, left, right):
    result = {
        "base_sha": left,
        "head_sha": right,
        "status": "git_error",
        "files": [],
        "path_count": 0,
        "merge_clean": None,
        "error": None,
    }
    try:
        if not SHA.fullmatch(left) or not SHA.fullmatch(right) or len(left) != len(right):
            raise GitError("Expected two pinned commit IDs")
        objects = os.fsdecode(
            read(
                repository, "rev-parse", "--path-format=absolute", "--git-path", "objects", limit=4096
            ).removesuffix(b"\n")
        )
        if not Path(objects).is_absolute() or "\n" in objects or "\r" in objects:
            raise GitError("Invalid Git object store")
        with tempfile.TemporaryDirectory(prefix="factory-merge-") as sandbox:
            repo = Path(sandbox)
            algo = "sha256" if len(left) == 64 else "sha1"
            read(repo, "init", "--bare", "--quiet", "--template=", "--object-format=" + algo)
            # No clone or checkout. The temporary repository owns refs, config,
            # index and all newly written tree/blob objects.
            (repo / "objects/info/alternates").write_bytes(os.fsencode(objects) + b"\n")
            state, files, count = _check(repo, left, right)
        result.update(status=state, files=files, path_count=count, merge_clean=state in ("clean", "overlap"))
    except (OSError, ValueError):
        result["error"] = (
            "Git could not compare these commits. Verify shared history, Git version and output size."
        )
    return result
