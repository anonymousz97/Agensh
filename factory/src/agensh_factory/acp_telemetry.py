"""Transactional ingestion of Agensh EventTap JSONL, fenced to a single assignment generation."""

import json
import math
import os
import stat
import time

from sqlalchemy import select

from .gitops import redact
from .ledger import fingerprint
from .models import Attempt, Event, SessionTrace, Usage
from .optimization import WARNINGS
from .session_trace import event_fingerprint, observe, trace_for
from .telemetry import record


def index_archive(db, settings, attempt_id):
    """Rebuild only historical turn projections. Never import extra usage or unobserved activity."""
    row = db.get(Attempt, attempt_id, with_for_update=True)
    if (
        not row
        or row.runtime != "agensh"
        or not row.generation
        or row.status
        not in (
            "review",
            "accepted",
            "failed",
            "rejected",
            "cancelled",
            "question",
            "planned",
            "tested",
            "staged",
        )
    ):
        raise ValueError("A terminal ACP execution is required")
    if db.get(SessionTrace, row.id):
        return 0
    offset = row.telemetry_offset
    if not offset or not row.telemetry_identity:
        raise ValueError("No previously verified archive cursor")
    row.telemetry_offset = 0
    added = ingest(db, settings, row, finished=True, archive_size=offset)
    if row.telemetry_offset != offset or not added:
        raise ValueError("Archive does not match its saved cursor")
    return added


def ingest(db, settings, row, finished=False, *, archive_size=None):
    path = settings.data / "attempts" / row.id / "acp" / "events.jsonl"
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        if finished:
            row.telemetry_error = "Agensh event feed unavailable"
        return 0
    try:
        info = os.fstat(descriptor)
        if archive_size is not None and info.st_size != archive_size:
            raise ValueError("Archive size does not match the saved cursor")
        if not stat.S_ISREG(info.st_mode):
            row.telemetry_error = "Agensh event source is not a regular file"
            return 0
        try:
            feed = trace_for(db, row, path.with_name("activity"))
        except ValueError as error:
            row.telemetry_error = str(error)
            return 0
        identity = f"{info.st_dev}:{info.st_ino}"
        if (
            row.telemetry_identity and row.telemetry_identity != identity
        ) or info.st_size < row.telemetry_offset:
            row.telemetry_error = "Agensh feed rotated/truncated; reconciliation required, cursor held"
            return 0
        if (
            row.telemetry_offset
            and feed.guard
            and fingerprint(descriptor, row.telemetry_offset) != feed.guard
        ):
            row.telemetry_error = "Agensh feed rewritten in place, cursor held"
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
        end = data.rfind(b"\n") + 1
        if end:
            feed.guard = fingerprint(descriptor, row.telemetry_offset + end)
        elif len(data) >= 4 * 1024 * 1024:
            row.telemetry_error = "Agensh event exceeds line size limit"
    finally:
        os.close(descriptor)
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
            if not isinstance(seq, int) or isinstance(seq, bool) or not 1 <= seq <= 2**63 - 1:
                raise ValueError("Invalid event sequence")
            if (
                not isinstance(at, (int, float))
                or isinstance(at, bool)
                or not 0 <= at < 253402300800000
                or not math.isfinite(at)
            ):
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
                "optimization.warning",
            ):
                raise ValueError("Unknown Agensh event kind")
            if kind == "optimization.warning" and item.get("status") not in WARNINGS:
                raise ValueError("Unknown optimization warning")
            key = f"acp:{row.id}:{row.generation}:{seq}"
            digest = event_fingerprint(raw)
            previous = db.scalar(
                select(Event).where(Event.project_id == row.project_id, Event.source_key == key)
            )
            if previous:
                if previous.detail.get("digest", digest) != digest:
                    raise ValueError("Sequence reused with different event payload")
                if archive_size is None or seq <= feed.last_seq:
                    continue
                if (
                    previous.attempt_id != row.id
                    or previous.kind != "acp." + kind
                    or abs(previous.created_at - at / 1000) > 0.001
                ):
                    raise ValueError("Archive event differs from stored evidence")
            elif archive_size is not None:
                raise ValueError("Unverified event in archive")
            detail = {"run_id": row.run_id, "generation": row.generation, "seq": seq, "source": "agensh-acp"}
            for field in ("kind", "status", "stop", "reason", "native_session"):
                if field in item:
                    detail[field] = redact(item[field])[:500]
            detail["digest"] = digest
            observe(db, row, feed, item, seq, at / 1000, kind, detail)
            if archive_size is not None:
                added += 1
                db.flush()
                continue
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
        except (ValueError, TypeError, RecursionError) as error:
            if archive_size is not None:
                raise ValueError("Invalid event in archive") from error
            row.telemetry_error = (
                "Malformed ACP event"
                if isinstance(error, (json.JSONDecodeError, UnicodeError, RecursionError))
                else str(error)[:500]
            )
    row.telemetry_offset += end
    if finished and feed.closed_at is None and not row.telemetry_error:
        row.telemetry_error = "Session end missing from ACP event feed"
    if (
        archive_size is None
        and finished
        and not db.scalar(select(Usage.id).where(Usage.attempt_id == row.id))
    ):
        record(
            db, row.project_id, f"acp:{row.id}:missing", {"agent": "agensh/codex", "ts": time.time()}, row.id
        )
    return added
