"""Bounded, read-only access to files owned by one Factory attempt."""

import os
import re
import stat
import time
from contextlib import ExitStack

ID = re.compile(r"[0-9a-f]{32}")
MAX_BYTES = 1024 * 1024


def live(row):
    return (
        row.status == "running"
        and row.generation
        and row.slot is not None
        and (row.lease_until or 0) > time.time()
    )


def regular(data, attempt, *parts, limit=MAX_BYTES, captured_at=None):
    """Pin each parent and refuse links, special files and concurrent writes."""
    if not ID.fullmatch(attempt) or not parts or any(p in ("", ".", "..") or "/" in p for p in parts):
        raise OSError("Invalid attempt path")
    with ExitStack() as stack:
        parent = None
        for segment in (data, "attempts", attempt, *parts[:-1]):
            parent = os.open(segment, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(parts[-1], os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK, dir_fd=parent)
        stack.callback(os.close, fd)
        meta = os.fstat(fd)
        if (
            not stat.S_ISREG(meta.st_mode)
            or meta.st_nlink != 1
            or meta.st_uid != os.getuid()
            or meta.st_size > limit
            or (captured_at is not None and max(meta.st_mtime, meta.st_ctime) > captured_at)
            or meta.st_mode & 0o022
        ):
            raise OSError("Unsafe or stale file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(meta.st_size + 1)
        final = os.fstat(fd)
        if (
            len(raw) != meta.st_size
            or final.st_mtime_ns != meta.st_mtime_ns
            or final.st_nlink != 1
            or final.st_ctime_ns != meta.st_ctime_ns
        ):
            raise OSError("File changed during read")
        return raw
