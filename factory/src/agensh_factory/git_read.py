"""Bound local mirror reads in time and bytes, including output without newlines."""

import os
import re
import selectors
import subprocess
import tempfile
import time
from contextlib import nullcontext
from functools import lru_cache

from .domain import Rejected
from .evidence import excerpt
from .gitops import GitError, git_environment

SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
MAX_REFS = 20000


def bounded(repository, *args, limit=2**20, timeout=8, stdin=b"", truncate=False, env=None):
    command = [
        "git",
        "--no-pager",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "protocol.ext.allow=never",
        "-c",
        "core.fsmonitor=false",
        "-C",
        str(repository),
        *args,
    ]
    environment = {
        **git_environment(),
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "LC_ALL": "C",
        **(env or {}),
    }
    started = time.monotonic()
    stream = tempfile.TemporaryFile() if stdin else nullcontext(subprocess.DEVNULL)
    with stream as input_file, selectors.DefaultSelector() as readers:
        if stdin:
            input_file.write(stdin)
            input_file.seek(0)
        with subprocess.Popen(
            command, stdin=input_file, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environment
        ) as child:
            try:
                readers.register(child.stdout, selectors.EVENT_READ)
                data = bytearray()
                while True:
                    remaining = timeout - (time.monotonic() - started)
                    if remaining <= 0 or not readers.select(remaining):
                        raise GitError("Git observation timed out")
                    chunk = os.read(child.stdout.fileno(), min(65536, limit + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > limit:
                        if truncate:
                            return bytes(data[:limit]), True, None
                        raise GitError("Git output exceeded the observation limit")
                status = child.wait(timeout=max(0.05, timeout - (time.monotonic() - started)))
                return bytes(data), False, status
            except subprocess.TimeoutExpired:
                raise GitError("Git observation timed out") from None
            finally:
                if child.poll() is None:
                    child.kill()


def read(repo, *args, **kwargs):
    output, _, status = bounded(repo, *args, **kwargs)
    if status != 0:
        raise GitError("Cannot read the selected Git revisions in this project")
    return output


def branches(repo):
    data = read(
        repo,
        "for-each-ref",
        "--sort=refname",
        f"--count={MAX_REFS + 1}",
        "--format=%(refname:lstrip=2)%09%(objectname)",
        "refs/heads",
        limit=8 * 1024 * 1024,
    )
    result = {}
    for raw in data.split(b"\n"):
        if not raw:
            continue
        try:
            name, sha = raw.decode("utf-8").split("\t")
        except ValueError:
            raise GitError("Unrecognized Git branch name") from None
        if not SHA.fullmatch(sha) or not name:
            raise GitError("Invalid Git branch")
        result[name] = sha
    if len(result) > MAX_REFS:
        raise GitError(f"Factory can observe at most {MAX_REFS} branches per mirror")
    return result


def pin(repo, refs, ref, expected=None):
    """User input is a full object id or an exact key, never revision syntax."""
    if SHA.fullmatch(ref):
        sha = (
            read(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}", limit=100)
            .decode()
            .strip()
        )
        if sha != ref:
            raise GitError("Expected a commit ID")
    elif ref in refs:
        sha = refs[ref]
    else:
        raise GitError("Choose a branch in this project or a full commit ID")
    if expected is not None and sha != expected:
        raise Rejected("Branch changed. Refresh before comparing revisions")
    return sha


@lru_cache(maxsize=2048)
def _distance(repo, base, sha):
    if sha == base:
        return 0, 0
    behind, ahead = read(
        repo, "rev-list", "--left-right", "--count", base + "..." + sha, limit=80, timeout=2
    ).split()
    return int(ahead), int(behind)


@lru_cache(maxsize=128)
def distances(repo, base, page):
    if not page:
        return {}
    # Newer Git walks the DAG once. On older hosts use the pinned IDs directly.
    output, _, status = bounded(
        repo,
        "for-each-ref",
        "--format=%(objectname)%09%(ahead-behind:" + base + ")",
        *["refs/heads/" + name for name, _ in page],
        limit=2**20,
        timeout=6,
    )
    result = {}
    if status == 0:
        for line in output.splitlines():
            sha, ahead, behind = line.split()
            result[sha.decode()] = (int(ahead), int(behind))
    deadline = time.monotonic() + 5
    for _, sha in page:
        if time.monotonic() > deadline:
            raise GitError("Git history too large. Request a smaller page")
        if sha not in result:
            result[sha] = _distance(repo, base, sha)
    return result


@lru_cache(maxsize=64)
def commits(repo, roots, offset, limit):
    raw = read(
        repo,
        "log",
        "--no-decorate",
        "--no-show-signature",
        "--topo-order",
        "-z",
        "--format=%H%x00%P%x00%ct%x00%s",
        f"--skip={offset}",
        f"--max-count={limit + 1}",
        "--stdin",
        "--",
        stdin=roots,
        limit=4 * 1024 * 1024,
    )
    fields = iter(raw.removesuffix(b"\x00").decode("utf-8", "replace").split("\x00") if raw else [])
    result = []
    try:
        for sha, parents, stamp, subject in zip(fields, fields, fields, fields, strict=True):
            if not SHA.fullmatch(sha) or not all(SHA.fullmatch(p) for p in parents.split()):
                raise ValueError
            result.append(
                dict(sha=sha, parents=parents.split(), timestamp=int(stamp), subject=excerpt(subject)[:500])
            )
    except ValueError:
        raise GitError("Unreadable commit metadata") from None
    return result


def worktrees(repo):
    raw = read(repo, "worktree", "list", "--porcelain", "-z")
    result = []
    for block in raw.decode("utf-8", "replace").split("\0\0"):
        entries = {line.partition(" ")[0]: line.partition(" ")[2] for line in block.split("\0") if line}
        if "worktree" in entries:
            result.append(
                dict(
                    kind="bare" if "bare" in entries else "linked",
                    branch=entries.get("branch", "").removeprefix("refs/heads/") or None,
                    sha=entries.get("HEAD"),
                )
            )
    return result


def diff(repo, base, head, expected_base=None, expected_head=None, *, stat_only=False):
    refs = {} if SHA.fullmatch(base) and SHA.fullmatch(head) else branches(repo)
    left, right = pin(repo, refs, base, expected_base), pin(repo, refs, head, expected_head)
    args = [
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--ignore-submodules=none",
        "--submodule=short",
    ]
    stat = read(repo, *args, "--shortstat", left, right, "--", limit=2048)
    if stat_only:
        # bounded() fixes LC_ALL=C. Git omits zero counts and prints nothing for equal trees.
        files = added = deleted = 0
        if stat.strip():
            counts = re.fullmatch(
                rb"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?",
                stat.strip(),
            )
            if not counts:
                raise GitError("Unrecognized Git shortstat")
            files, added, deleted = map(int, counts.groups(default=b"0"))
        return dict(base_sha=left, head_sha=right, files=files, added=added, deleted=deleted)
    raw, clipped, status = bounded(repo, *args, "--unified=3", left, right, "--", limit=150000, truncate=True)
    if status not in (None, 0):
        raise GitError("Cannot read patch for the selected revisions")
    original = raw.decode("utf-8", "replace")
    safe = excerpt(original, limit=150000)
    return dict(
        base_sha=left,
        head_sha=right,
        stat=stat.decode("utf-8", "replace").strip(),
        patch=safe,
        truncated=clipped,
        redacted=safe != original.rstrip("\n"),
    )
