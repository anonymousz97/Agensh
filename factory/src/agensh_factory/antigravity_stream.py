"""Project one agy stream-json invocation into a bounded session and a replay-safe ledger."""

import json
import re

from sqlalchemy import select

from .direct_stream import emit, read_batch
from .evidence import index
from .models import SessionTurn, Usage
from .session_trace import trace_for
from .telemetry import count, record

EDIT = {"edit_file", "write_file", "write_to_file", "multi_replace_file_content", "replace_file_content"}
TERMINAL = {"run_command", "command", "execute_command"}
READ = {"read_file", "view_file", "list_dir", "find_by_name", "grep_search", "search_files"}
TOOLS = EDIT | TERMINAL | READ


def normalized(raw):
    if not isinstance(raw, dict):
        return None
    new = count(raw.get("input_tokens"))
    output = count(raw.get("output_tokens"))
    cached = count(raw.get("cache_read_tokens", 0))
    thinking = count(raw.get("thinking_tokens", 0))
    if None in (new, output, cached, thinking) or thinking > output or count(new + cached) is None:
        return None
    # agy reports uncached input, cache reads separately, and thinking within output.
    if "total_tokens" in raw and count(raw["total_tokens"]) != new + output:
        return None
    result = dict(input_tokens=new + cached, output_tokens=output)
    if "cache_read_tokens" in raw:
        result["cached_input_tokens"] = cached
    if "thinking_tokens" in raw:
        result["reasoning_tokens"] = thinking
    return result


def charge(db, row, key, usage=None):
    record(
        db,
        row.project_id,
        f"antigravity:{row.id}:{key}",
        dict(agent="antigravity", model=row.agent_profile["model"], usage=usage),
        row.id,
        provider="antigravity",
    )


def reconcile(db, row, total):
    """Per-step usage drives live budgets. The final result is cumulative, never a second turn."""
    if total is None:
        charge(db, row, "missing")
        return
    seen = list(
        db.scalars(
            select(Usage.raw_usage).where(
                Usage.attempt_id == row.id,
                Usage.project_id == row.project_id,
                Usage.generation == row.generation,
                Usage.provider == "antigravity",
            )
        )
    )
    if not seen:
        charge(db, row, "total", total)
        return
    delta = {k: v - sum((u or {}).get(k, 0) for u in seen) for k, v in total.items()}
    if (
        any(n < 0 for n in delta.values())
        or delta.get("cached_input_tokens", 0) > delta["input_tokens"]
        or delta.get("reasoning_tokens", 0) > delta["output_tokens"]
    ):
        charge(db, row, "missing")
    elif any(delta.values()):
        charge(db, row, "remainder", delta)


def update(activity, native, **item):
    if activity:
        # Reuse the same bounded, redacted public message/edit/terminal projections as direct Codex.
        activity.observe(native, "item.completed", {"item": item}, defer=True)


def failure(message):
    # Map failures to actionable categories. Never echo provider diagnostics into the control plane.
    text = message.lower()[:4096] if isinstance(message, str) else ""
    if any(key in text for key in ("quota", "rate limit", "resource_exhausted", "429")):
        return "Antigravity quota unavailable. Check agy usage for the selected profile"
    if any(key in text for key in ("unauthenticated", "login", "sign in", "401")):
        return "Antigravity authentication failed. Sign in again on the worker for this profile"
    return "Antigravity did not complete the assigned turn. Check the selected profile and model"


def project(db, row, feed, event, activity):
    kind = event["event"]
    fields = event[kind]
    if not isinstance(fields, dict):
        raise ValueError
    if kind == "init":
        native = event["conversation_id"]
        if (
            row.native_session
            or not isinstance(native, str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,120}", native)
            or fields.get("cwd") != row.workspace
            or fields.get("model") != row.agent_profile["model"]
            or fields.get("permission_mode") != "request-review"
        ):
            raise ValueError
        emit(db, row, feed, "session.native", native_session=native)
        emit(db, row, feed, "turn.begin", turn=1)
        return
    if not row.native_session or fields.get("conversation_id") != row.native_session or feed.active_turn != 1:
        raise ValueError
    if kind == "step_update":
        n = count(fields.get("step_index"))
        if n is None:
            raise ValueError
        state = fields.get("state")
        if state == "DONE" and (usage := normalized(fields.get("usage"))):
            charge(db, row, f"step:{n}", usage)
        if fields.get("step_type") == "tool" and state in ("ACTIVE", "DONE", "ERROR", "FAILED", "CANCELLED"):
            # ACTIVE can stream multiple updates for a single call. Some tools only report completion.
            name = fields.get("tool_name")
            tool = name if name in TOOLS else "tool"
            emit(db, row, feed, "tool.begin", step=n, tool=tool)
            if state != "ACTIVE":
                status = "completed" if state == "DONE" else "cancelled" if state == "CANCELLED" else "failed"
                fresh = emit(db, row, feed, "tool.end", step=n, tool=tool, status=status)
                if fresh and (name in EDIT or name in TERMINAL):
                    update(
                        activity,
                        row.native_session,
                        type="file_change" if name in EDIT else "command_execution",
                        status=status,
                    )
        # No text deltas, thoughts, user input, tool arguments or output in the public journal.
    elif kind == "result":
        if count(fields.get("num_turns")) != 1:
            raise ValueError
        success = fields.get("status") == "SUCCESS" and not fields.get("error")
        reconcile(db, row, normalized(fields.get("usage")))
        emit(db, row, feed, "turn.end", turn=1, stop="completed" if success else "failed")
        if not success:
            row.telemetry_error = failure(fields.get("error"))
        elif isinstance(fields.get("response"), str) and fields["response"]:
            index(db, row, agent_text=fields["response"])
            update(activity, row.native_session, type="agent_message", text=fields["response"])
    else:
        raise ValueError


def ingest(db, row, path, reason=None, *, activity=None):
    if row.runtime != "antigravity" or not row.generation or not row.agent_profile:
        return False
    try:
        feed = trace_for(db, row, path)
        if feed.closed_at:
            return feed.stop_reason == "completed" and not row.telemetry_error
        batch, _ = read_batch(path, row, feed, bool(reason))
    except (OSError, ValueError):
        row.telemetry_error = "Antigravity log unavailable, oversized or changed. Cursor held"
        if reason:
            charge(db, row, "missing")
        return False
    for line in batch.splitlines():
        if row.telemetry_error:
            break
        try:
            project(db, row, feed, json.loads(line), activity)
        except (KeyError, TypeError, ValueError, RecursionError):
            row.telemetry_error = "Unexpected Antigravity session, model, workspace, permissions or event"
    if activity:
        activity.flush()
    if not reason:
        return False
    turn = db.get(SessionTurn, (row.id, 1))
    if not turn or not turn.stop:
        charge(db, row, "missing")
        row.telemetry_error = row.telemetry_error or failure(None)
    success = reason == "completed" and not row.telemetry_error and turn and turn.stop == "completed"
    emit(db, row, feed, "session.end", reason="failed" if not success and reason == "completed" else reason)
    return bool(success)
