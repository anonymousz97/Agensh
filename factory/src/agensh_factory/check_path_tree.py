"""Observe explicit relative paths in the tree of a local mirror commit."""

import re
from collections.abc import Iterable
from os import fsencode
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal

from .git_read import SHA, bounded
from .gitops import GitError

_TIMEOUT = 2
_MAX_BYTES = 1024 * 1024
_MAX_PROCESSES = 32
_OBJECT_METADATA = "--batch-check=%(objectname) %(objecttype)"
_ENTRY = re.compile(
    rb"(040000 tree|100644 blob|100755 blob|120000 blob|160000 commit) ([a-f0-9]{40}|[a-f0-9]{64})"
)

PathState = Literal["present", "missing", "unverified"]


def _tree_entries(data: bytes, oid_length: int) -> dict[bytes, tuple[bytes, str]] | None:
    if not data:
        return {}
    if not data.endswith(b"\0"):
        return None
    entries = {}
    for record in data[:-1].split(b"\0"):
        header, _, name = record.partition(b"\t")
        match = _ENTRY.fullmatch(header)
        if not match or not name or b"/" in name or name in entries:
            return None
        mode_type, oid = match.groups()
        if len(oid) != oid_length:
            return None
        entries[name] = (mode_type[:6], oid.decode("ascii"))
    return entries


def observe_paths(mirror: Path, sha: str | None, paths: Iterable[str]) -> dict[str, PathState]:
    """Classify normalized relative paths using only local Git metadata."""
    results: dict[str, PathState] = dict.fromkeys(paths, "unverified")
    if not results or not isinstance(sha, str) or not SHA.fullmatch(sha):
        return results

    deadline = monotonic() + _TIMEOUT
    try:
        with TemporaryDirectory() as directory:
            # Older Git can start a fetch despite GIT_NO_LAZY_FETCH and protocol restrictions.
            # Supply only a local object store and a config without any promisor remotes.
            common = Path(directory)
            (common / "refs").mkdir()
            object_format = "sha256" if len(sha) == 64 else "sha1"
            (common / "config").write_text(
                f"[core]\n\tbare = true\n\trepositoryformatversion = 1\n"
                f"[extensions]\n\tobjectFormat = {object_format}\n",
                encoding="ascii",
            )
            env = {
                "GIT_ALLOW_PROTOCOL": "",
                "GIT_COMMON_DIR": str(common),
                "GIT_OBJECT_DIRECTORY": str(mirror.absolute() / "objects"),
            }
            _observe_paths(mirror, sha, results, deadline, env)
    except OSError:
        pass
    return results


def _observe_paths(
    mirror: Path, sha: str, results: dict[str, PathState], deadline: float, env: dict[str, str]
) -> None:
    bytes_left = _MAX_BYTES
    processes_left = _MAX_PROCESSES

    def read_metadata(*args: str, stdin: bytes = b"") -> bytes | None:
        nonlocal bytes_left, processes_left
        remaining = deadline - monotonic()
        if remaining <= 0 or bytes_left <= 0 or processes_left <= 0:
            return None
        processes_left -= 1
        try:
            output, truncated, status = bounded(
                mirror,
                "--git-dir=.",
                *args,
                timeout=remaining,
                limit=bytes_left,
                stdin=stdin,
                truncate=True,
                env=env,
            )
        except (GitError, OSError):
            # A failed read can discard bytes that count toward the total.
            bytes_left = 0
            return None
        bytes_left -= len(output)
        if truncated or status != 0 or monotonic() > deadline:
            return None
        return output

    def has_type(oid: str, kind: bytes) -> bool:
        # Inspect the type without peeling or accepting a different resolved ID.
        encoded = oid.encode("ascii")
        metadata = read_metadata("cat-file", _OBJECT_METADATA, stdin=encoded + b"\n")
        return metadata == encoded + b" " + kind + b"\n"

    if not has_type(sha, b"commit"):
        return

    # Read the commit's tree header without asking Git to peel the commit.
    commit = read_metadata("cat-file", "commit", sha)
    if commit is None:
        return
    header, newline, _ = commit.partition(b"\n")
    key, _, oid = header.partition(b" ")
    if not newline or key != b"tree" or len(oid) != len(sha):
        return
    root = oid.decode("ascii", errors="replace")
    if not SHA.fullmatch(root) or not has_type(root, b"tree"):
        return

    trees: dict[str, dict[bytes, tuple[bytes, str]] | None] = {}
    verified_subtrees = {root: True}
    for path in results:
        if path == ".":
            results[path] = "present"
            continue
        try:
            encoded = fsencode(path)
        except UnicodeError:
            continue
        parts = encoded.split(b"/")
        if b"\0" in encoded or any(part in (b"", b".", b"..") for part in parts):
            continue

        tree = root
        for index, part in enumerate(parts):
            if tree not in trees:
                data = read_metadata("ls-tree", "-z", "--full-tree", tree, "--")
                trees[tree] = _tree_entries(data, len(sha)) if data is not None else None
            entries = trees[tree]
            if entries is None:
                break
            entry = entries.get(part)
            if entry is None:
                results[path] = "missing"
                break
            mode, tree = entry
            if mode == b"040000":
                # A tree entry's mode does not guarantee the referenced object's type.
                if tree not in verified_subtrees:
                    verified_subtrees[tree] = has_type(tree, b"tree")
                if not verified_subtrees[tree]:
                    break
            if index == len(parts) - 1 and mode in (b"040000", b"100644", b"100755"):
                results[path] = "present"
            if mode != b"040000":
                break
