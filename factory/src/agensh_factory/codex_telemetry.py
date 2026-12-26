"""Direct codex exec produces JSONL without timestamps. Record only local observations."""

import json
import re

from .direct_stream import emit, read_batch
from .evidence import index
from .models import SessionTurn
from .session_trace import trace_for
from .telemetry import record

TOOLS = ("command_execution", "file_change", "mcp_tool_call", "web_search", "dynamic_tool_call")


def entries(data):
    for number, line in enumerate(data.splitlines()):
        try:
            item = json.loads(line)
        except (ValueError, RecursionError):
            continue  # The private log may also contain CLI diagnostics.
        if isinstance(item, dict):
            yield number, item


def reconcile(db, row, data):
    started = False
    completed = False
    summary = None
    for number, item in entries(data):
        kind = item.get("type")
        if kind == "thread.started" and item.get("thread_id") != row.native_session:
            break
        if kind == "turn.started":
            started = True
        if kind == "item.completed" and started and not completed:
            value = item.get("item")
            if (
                isinstance(value, dict)
                and value.get("type") == "agent_message"
                and value.get("phase") in (None, "final_answer")
            ):
                text = value.get("text")
                if isinstance(text, str) and text.strip():
                    summary = text
        if kind == "turn.completed":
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
