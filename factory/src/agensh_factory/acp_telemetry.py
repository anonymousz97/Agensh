"""Transactional ingestion of Agensh EventTap JSONL, fenced to a single assignment generation."""

import json
import math
import os
import stat
import time

from sqlalchemy import select

from .gitops import redact
from .models import Event, Usage
from .telemetry import record


def ingest(db, settings, row, finished=False):
    path = settings.data / "attempts" / row.id / "acp" / "events.jsonl"
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        if finished:
            row.telemetry_error = "Agensh event feed unavailable"
        return 0
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            row.telemetry_error = "Agensh event source is not a regular file"
            return 0
        identity = f"{info.st_dev}:{info.st_ino}"
        if (
            row.telemetry_identity and row.telemetry_identity != identity
        ) or info.st_size < row.telemetry_offset:
            row.telemetry_error = "Agensh feed rotated/truncated; reconciliation required, cursor held"
            return 0
        row.telemetry_identity = identity
        if info.st_size > 32 * 1024 * 1024:
            row.telemetry_error = "Agensh feed exceeded 32 MiB limit"
            return 0
        data = os.pread(
            descriptor,
            min(info.st_size - row.telemetry_offset, (32 if finished else 4) * 1024 * 1024),
            row.telemetry_offset,
        )
    finally:
        os.close(descriptor)
    end = data.rfind(b"\n") + 1
    if finished and end < len(data):
        row.telemetry_error = "Partial line at end of Agensh event feed"
    added = 0
    for raw in data[:end].splitlines():
        try:
            item = json.loads(raw)
            if (
                not isinstance(item, dict)
                or item.get("session") != row.generation
                or item.get("agent") != row.id
            ):
                raise ValueError("Event belongs to another assignment generation")
            seq, at = item.get("seq"), item.get("at_ms")
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
                raise ValueError("Invalid event sequence")
            if not isinstance(at, (int, float)) or isinstance(at, bool) or not math.isfinite(at) or at < 0:
                raise ValueError("Invalid event timestamp")
            kind = item.get("event")
            if kind not in (
                "session.begin",
                "session.end",
                "session.native",
                "turn.begin",
                "turn.end",
                "tool.begin",
                "tool.end",
                "model.usage",
                "model.usage_warning",
            ):
                raise ValueError("Unknown Agensh event kind")
            key = f"acp:{row.id}:{row.generation}:{seq}"
            if db.scalar(select(Event.id).where(Event.project_id == row.project_id, Event.source_key == key)):
                continue
            detail = {"run_id": row.run_id, "generation": row.generation, "seq": seq, "source": "agensh-acp"}
            for field in ("tool", "kind", "call", "status", "stop", "reason", "native_session"):
                if field in item:
                    detail[field] = redact(item[field])[:500]
            if kind == "session.native":
                native = item.get("native_session")
                if not isinstance(native, str) or not 1 <= len(native) <= 120:
                    raise ValueError("Invalid native session identity")
                row.native_session = native
            if kind == "model.usage_warning":
                row.telemetry_error = "Native usage counter unavailable/reset; usage is partial"
            if kind == "model.usage":
                usage = item.get("usage")
                if not isinstance(usage, dict) or any(
                    type(usage.get(k)) is not int or not 0 <= usage[k] <= 2_000_000_000
                    for k in ("input_tokens", "output_tokens", "cached_input_tokens")
                ):
                    raise ValueError("Invalid normalized usage")
                record(
                    db,
                    row.project_id,
                    key,
                    {"agent": "agensh/codex", "model": item.get("model"), "usage": usage, "ts": at / 1000},
                    row.id,
                )
            db.add(
                Event(
                    project_id=row.project_id,
                    attempt_id=row.id,
                    source_key=key,
                    kind="acp." + kind,
                    actor="agensh",
                    detail=detail,
                    created_at=at / 1000,
                )
            )
            db.flush()
            added += 1
        except (ValueError, TypeError) as error:
            row.telemetry_error = str(error)[:500]
    row.telemetry_offset += end
    if finished and not db.scalar(select(Usage.id).where(Usage.attempt_id == row.id)):
        record(
            db, row.project_id, f"acp:{row.id}:missing", {"agent": "agensh/codex", "ts": time.time()}, row.id
        )
    return added
