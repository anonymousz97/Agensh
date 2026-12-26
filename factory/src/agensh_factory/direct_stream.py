"""Generation-bound log cursors and session events shared by direct CLIs."""

import os
import stat
import time

from sqlalchemy import select

from .ledger import fingerprint
from .models import Event
from .session_trace import observe

LIMIT = 20 * 1024 * 1024


def read_batch(path, row, feed, final):
    # While the CLI is live, read only complete new records. At exit also
    # reconcile usage by the same line numbers used by previous releases.
    start = row.telemetry_offset
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        identity = f"{info.st_dev}:{info.st_ino}"
        if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
            raise ValueError("Invalid direct CLI log")
        if (
            (row.telemetry_identity and identity != row.telemetry_identity)
            or info.st_size < start
            or (start and fingerprint(stream, start) != feed.guard)
        ):
            raise ValueError("Direct CLI log changed")
        offset = 0 if final else start
        data = os.pread(stream.fileno(), info.st_size - offset, offset)
        end = len(data) if final else data.rfind(b"\n") + 1
        row.telemetry_identity = identity
        row.telemetry_offset = offset + end
        feed.guard = fingerprint(stream, row.telemetry_offset)
    return data[start - offset : end], data if final else None


def emit(db, row, feed, kind, *, step=None, **fields):
    seq, now = feed.last_seq + 1, time.time()
    key = f"exec:{row.id}:{row.generation}:" + (str(seq) if step is None else f"{kind}:{step}")
    if step is not None and db.scalar(
        select(Event.id).where(Event.project_id == row.project_id, Event.source_key == key)
    ):
        return False
    source = "antigravity-cli" if row.runtime == "antigravity" else "codex-exec"
    detail = dict(run_id=row.run_id, generation=row.generation, seq=seq, source=source)
    item = dict(emitter=source, **fields)
    if "stop" in fields:
        detail["stop"] = fields["stop"]
    if "reason" in fields:
        detail["reason"] = fields["reason"]
    if "status" in fields:
        detail["status"] = fields["status"]
    if "tool" in fields:
        detail["kind"] = fields["tool"]
    observe(db, row, feed, item, seq, now, kind, detail)
    db.add(
        Event(
            project_id=row.project_id,
            attempt_id=row.id,
            source_key=key,
            kind=row.runtime + "." + kind,
            actor=row.runtime,
            detail=detail,
            created_at=now,
        )
    )
    db.flush()
    return True
