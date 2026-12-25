"""Direct codex exec produces JSONL without timestamps. Record only local observations."""

import json
import os
import re
import stat
import time

from .evidence import index
from .ledger import fingerprint
from .models import Event, SessionTurn
from .session_trace import observe, trace_for
from .telemetry import record

LIMIT = 20 * 1024 * 1024
TOOLS = ("command_execution", "file_change", "mcp_tool_call", "web_search", "dynamic_tool_call")


def read_batch(path, row, feed, final):
    # While the CLI is live, read only complete new records. At exit also
    # reconcile usage by the same line numbers used by previous releases.
    start = row.telemetry_offset
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        identity = f"{info.st_dev}:{info.st_ino}"
        if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
            raise ValueError("Invalid direct Codex log")
        if (
            (row.telemetry_identity and identity != row.telemetry_identity)
            or info.st_size < start
            or (start and fingerprint(stream, start) != feed.guard)
        ):
            raise ValueError("Direct Codex log changed")
        offset = 0 if final else start
        data = os.pread(stream.fileno(), info.st_size - offset, offset)
        end = len(data) if final else data.rfind(b"\n") + 1
        row.telemetry_identity = identity
        row.telemetry_offset = offset + end
        feed.guard = fingerprint(stream, row.telemetry_offset)
    return data[start - offset : end], data if final else None


def entries(data):
    for number, line in enumerate(data.splitlines()):
        try:
            item = json.loads(line)
        except (ValueError, RecursionError):
            continue  # The private log may also contain CLI diagnostics.
        if isinstance(item, dict):
            yield number, item


def reconcile(db, row, data):
    completed = False
    summary = None
    for number, item in entries(data):
        if item.get("type") == "thread.started" and item.get("thread_id") != row.native_session:
            break
        if item.get("type") == "item.completed":
            value = item.get("item")
            if isinstance(value, dict) and value.get("type") == "agent_message":
                summary = value.get("text")
        if item.get("type") == "turn.completed":
            if completed:
                # One ephemeral prompt per generation. Repeated completion
                # records cannot authorize another debit, even at a new offset.
                row.telemetry_error = "Repeated Codex turn completion"
                break
            raw = item.get("usage")
            usage = dict(raw) if isinstance(raw, dict) else {}
            for source, target in (
                ("cache_write_input_tokens", "cache_creation_input_tokens"),
                ("reasoning_output_tokens", "reasoning_tokens"),
            ):
                if source in usage:
                    usage[target] = usage[source]
            record(db, row.project_id, f"codex:{row.id}:{number}", {"agent": "codex", "usage": usage}, row.id)
            completed = True
    if not completed:
        record(db, row.project_id, f"codex:{row.id}:missing", {"agent": "codex"}, row.id)
    elif summary:
        index(db, row, agent_text=summary)


def emit(db, row, feed, kind, **fields):
    seq, now = feed.last_seq + 1, time.time()
    detail = dict(run_id=row.run_id, generation=row.generation, seq=seq, source="codex-exec")
    item = dict(emitter="codex-exec", **fields)
    if "stop" in fields:
        detail["stop"] = fields["stop"]
    if "reason" in fields:
        detail["reason"] = fields["reason"]
    if kind == "optimization.warning":
        detail["status"] = fields["status"]
    observe(db, row, feed, item, seq, now, kind, detail)
    db.add(
        Event(
            project_id=row.project_id,
            attempt_id=row.id,
            source_key=f"exec:{row.id}:{row.generation}:{seq}",
            kind="codex." + kind,
            actor="codex",
            detail=detail,
            created_at=now,
        )
    )
    db.flush()


def project(db, row, feed, item, watch):
    kind = item.get("type")
    if kind == "thread.started":
        native = item.get("thread_id")
        if not isinstance(native, str) or not re.fullmatch("[A-Za-z0-9_-]{1,120}", native):
            raise ValueError
        emit(db, row, feed, "session.native", native_session=native)
    elif kind == "turn.started":
        if not row.native_session:
            raise ValueError
        # The factory invokes a single ephemeral prompt per generation, without resume.
        emit(db, row, feed, "turn.begin", turn=1)
    elif kind in ("turn.completed", "turn.failed"):
        emit(db, row, feed, "turn.end", turn=1, stop=kind.split(".")[1])
    elif kind in ("item.started", "item.completed"):
        tool = item.get("item")
        if isinstance(tool, dict) and tool.get("type") in TOOLS:
            emit(db, row, feed, "tool.begin" if kind == "item.started" else "tool.end")
            if watch and kind == "item.completed":
                for warning in watch.observe(tool):
                    emit(db, row, feed, "optimization.warning", status=warning)


def ingest(db, row, path, reason=None, *, watch=None, activity=None):
    """Consume the current generation under the assignment lock. Only a confirmed turn can publish."""
    if not row.generation:
        if reason:
            reconcile(db, row, b"")
        return False
    try:
        feed = trace_for(db, row, path)
        if feed.closed_at:
            return feed.stop_reason == "completed" and not row.telemetry_error
        batch, complete = read_batch(path, row, feed, bool(reason))
    except (OSError, ValueError):
        row.telemetry_error = "Codex log unavailable, oversized or changed. Cursor held"
        if reason:
            reconcile(db, row, b"")
        return False
    for _, event in entries(batch):
        try:
            project(db, row, feed, event, watch)
            if activity and feed.active_turn and not row.telemetry_error:
                activity.observe(row.native_session, event.get("type"), event, defer=True)
        except ValueError:
            row.telemetry_error = "Inconsistent Codex thread or turn"
    if activity:
        activity.flush()
    if not reason:
        return False
    reconcile(db, row, complete)
    turn = db.get(SessionTurn, (row.id, 1))
    if not row.native_session or not turn or turn.stop != "completed":
        row.telemetry_error = row.telemetry_error or "Direct Codex turn did not complete"
    if feed.last_seq:
        emit(db, row, feed, "session.end", reason=reason)
    return reason == "completed" and not row.telemetry_error
