"""Scoped previews. A live checkout is advisory; a delivered comparison always uses the mirror."""

import hashlib
import os
import re
import stat
import tempfile
import time
from pathlib import Path

from fastapi import HTTPException

from .activity_io import ID, MAX_BYTES, live, regular
from .evidence import excerpt
from .git_read import SHA, bounded, read
from .gitops import GitError

MAX_FILES = 250
MAX_PATCH = 150_000
_FLAGS = ("--no-ext-diff", "--no-textconv", "--no-color", "--no-renames", "--ignore-submodules=all")
_PRIVATE = re.compile(
    r"(?i)^(?:[.]git|[.]ssh|[.]gnupg|[.]aws|[.]kube|[.]docker|[.]env.*|[.]netrc|[.]npmrc|[.]pypirc"
    r"|[.]git-credentials|id_(?:rsa|dsa|ed25519|ecdsa).*|.*[.](?:pem|key|p12|pfx|jks|kdbx|crt)"
    r"|(?:.*[._-])?(?:credentials?|secrets?|service[_-]?account|private[_-]?key)(?:[._-].*)?)$"
)
_STATUSES = {"A": "added", "D": "deleted", "M": "modified", "T": "modified"}


def safe_path(name):
    return (
        len(name) <= 1024
        and name.isprintable()
        and "\\" not in name
        and all(part not in ("", ".", "..") and not _PRIVATE.fullmatch(part) for part in name.split("/"))
        and excerpt(name) == name
    )


def parse_listing(raw):
    """Parse a complete --raw --no-abbrev -z --no-renames change list."""
    fields = raw.split(b"\x00")
    if fields.pop() or len(fields) % 2:
        raise GitError("Incomplete Git file listing")
    rows = {}
    for header, name in zip(fields[::2], fields[1::2], strict=True):
        old_mode, new_mode, old, new, kind = header.decode("ascii").split()
        if not name or name in rows or not old_mode.startswith(":"):
            raise GitError("Invalid Git file listing")
        rows[name] = (kind, old_mode[1:], old, new_mode, new)
    return rows


def _listing(repo, work, base, head):
    # The trusted mirror supplies configuration and objects even while the agent is editing.
    # Only the index and relative paths come from the assigned clone. Never run its drivers.
    env = {}
    if work:
        index = work / ".git/index"
        if index.resolve(strict=True) != index or not stat.S_ISREG(index.lstat().st_mode):
            raise OSError
        env = {"GIT_DIR": str(repo), "GIT_WORK_TREE": str(work), "GIT_INDEX_FILE": str(index)}
    args = (base, head) if head else (base,)
    raw = read(repo, "diff", "--raw", "--no-abbrev", "-z", *_FLAGS, *args, "--", env=env, timeout=2)
    rows = parse_listing(raw)
    if work:
        others = read(repo, "ls-files", "--others", "--exclude-standard", "-z", "--", env=env, timeout=2)
        for name in others.split(b"\x00")[:-1]:
            # A staged deletion can be re-created as an untracked file.
            if name in rows:
                _, mode, old, _, _ = rows[name]
                rows[name] = ("M", mode, old, "100644", None)
            else:
                rows[name] = ("A", "000000", None, "100644", None)
    return rows


def _content(repo, mode, oid):
    if mode == "000000":
        return None
    if not mode.startswith("100") or not oid or not SHA.fullmatch(oid):
        raise OSError
    return read(repo, "cat-file", "blob", oid, limit=MAX_BYTES, timeout=2)


def content_patch(before, after):
    # Filter entire blobs *before* cutting hunks, including secrets outside a visible hunk.
    filtered = False
    with tempfile.TemporaryDirectory() as directory:
        for name, data in (("before", before), ("after", after)):
            if data is None:
                continue
            if b"\x00" in data:
                raise UnicodeError
            text = data.decode("utf-8")
            safe = excerpt(text, limit=MAX_BYTES)
            filtered |= safe != text.removesuffix("\n")
            if text.endswith("\n"):
                safe += "\n"
            (Path(directory) / name).write_text(safe, encoding="utf-8")
        raw, cut, status = bounded(
            directory,
            "diff",
            "--no-index",
            *_FLAGS,
            "--unified=3",
            "--",
            "before" if before is not None else os.devnull,
            "after" if after is not None else os.devnull,
            limit=MAX_PATCH,
            truncate=True,
            timeout=2,
        )
    if status not in (0, 1, None):
        raise GitError("Cannot compare files")
    text = raw.decode("utf-8", "replace")
    first = text.find("\n@@ ")
    patch = text[first + 1 :] if first != -1 else ""
    return dict(
        patch=patch,
        redacted=filtered,
        truncated=cut,
        added=sum(line.startswith("+") for line in patch.split("\n")),
        deleted=sum(line.startswith("-") for line in patch.split("\n")),
        reason=None if patch else "empty",
    )


def _detail(data, repo, row, work, name, entry):
    _, old_mode, old, new_mode, new = entry
    try:
        before = _content(repo, old_mode, old)
        if work and new_mode != "000000":
            after = regular(data, row.id, "work", *name.split("/"))
        else:
            after = _content(repo, new_mode, new)
        return content_patch(before, after)
    except UnicodeError:
        reason = "binary"
    except (OSError, GitError):
        reason = "unavailable"
    return dict(reason=reason, patch="", redacted=False, truncated=False, added=None, deleted=None)


def changes(data, row, file_id=None):
    base, head = row.base_sha, row.head_sha
    result = dict(
        project_id=row.project_id,
        task_id=row.task_id,
        attempt_id=row.id,
        run_id=row.run_id,
        base_sha=base,
        head_sha=head,
        observed_at=time.time(),
        source="unavailable",
    )
    entries = {}
    work = None
    if ID.fullmatch(row.id) and ID.fullmatch(row.project_id) and SHA.fullmatch(base or ""):
        repo = data / "projects" / row.project_id / "repository.git"
        try:
            if repo.resolve(strict=True) != repo:
                raise OSError
            if not head and live(row):
                work = data / "attempts" / row.id / "work"
                if row.workspace != str(work) or work.resolve(strict=True) != work:
                    raise OSError
            if work or SHA.fullmatch(head or ""):
                entries = _listing(repo, work, base, head)
                result["source"] = "live" if work else "revision"
        except (OSError, ValueError, RuntimeError):
            pass
    files = []
    hidden = 0
    for raw, entry in sorted(entries.items()):
        try:
            name = raw.decode("utf-8")
        except UnicodeError:
            hidden += 1
            continue
        if entry[0] not in _STATUSES or not safe_path(name):
            hidden += 1
            continue
        # A URL identifies a server-listed change, never a client-selected file path.
        key = hashlib.sha256(row.id.encode() + b"\0" + raw).hexdigest()[:32]
        if key == file_id:
            return dict(**result, file_id=key, path=name, **_detail(data, repo, row, work, name, entry))
        files.append(dict(id=key, path=name, status=_STATUSES[entry[0]]))
        if len(files) > MAX_FILES:
            break
    if file_id is not None:
        raise HTTPException(404, "File no longer listed")
    return dict(**result, files=files[:MAX_FILES], hidden=hidden, truncated=len(files) > MAX_FILES)
