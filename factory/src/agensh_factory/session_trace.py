"""Track a single emitter, active turn and last observed harness activity."""

import hashlib
import re
import stat
import time

from .gitops import redact
from .models import SessionTrace, SessionTurn


def trace_for(db, row, activity):
    feed = db.get(SessionTrace, row.id)
    if not feed:
        feed = SessionTrace(attempt_id=row.id, generation=row.generation)
        db.add(feed)
        db.flush()
    if row.generation != feed.generation:
        raise ValueError("ACP generation changed")
    try:
        sample = activity.lstat()
        if stat.S_ISREG(sample.st_mode) and 0 <= sample.st_mtime <= time.time() + 5:
            feed.activity_at = max(feed.activity_at or 0, sample.st_mtime)
    except OSError:
        pass
    return feed


def event_fingerprint(raw):
    return hashlib.sha256(raw).hexdigest()


def observe(db, row, feed, item, seq, at, kind, detail):
    if item.get("account", row.run_id) != row.run_id:
        raise ValueError("Event belongs to another run")
    emitter = item.get("emitter", "legacy")
    if not isinstance(emitter, str) or not re.fullmatch("[a-zA-Z0-9._-]{1,40}", emitter):
        raise ValueError("Invalid event emitter")
    if feed.emitter and feed.emitter != emitter:
        raise ValueError("Event emitter restarted, reconciliation required")
    if seq <= feed.last_seq or feed.closed_at is not None:
        raise ValueError("Out-of-order event or generation already closed")
    if kind == "session.native":
        native = item.get("native_session")
        if not isinstance(native, str) or not 1 <= len(native) <= 120:
            raise ValueError("Invalid native session identity")
        if row.native_session and native != row.native_session:
            raise ValueError("Reconnect changed the native session")
        row.native_session = native
    if kind in ("turn.begin", "turn.end"):
        number = item.get("turn")
        if type(number) is not int or not 1 <= number <= 2_000_000_000:
            raise ValueError("Invalid turn number")
        turn = db.get(SessionTurn, (row.id, number))
        if kind == "turn.begin":
            if turn or feed.active_turn is not None:
                raise ValueError("Duplicate or overlapping turn")
            feed.active_turn = number
            db.add(SessionTurn(attempt_id=row.id, number=number, started_at=at))
        else:
            if not turn or feed.active_turn != number:
                raise ValueError("No matching active turn")
            turn.ended_at = at
            turn.stop = redact(item.get("stop") or "unknown")[:120]
            feed.active_turn = None
        detail["turn"] = number
    elif feed.active_turn is not None:
        detail["turn"] = feed.active_turn
        if kind == "tool.begin":
            db.get(SessionTurn, (row.id, feed.active_turn)).tool_calls += 1
    if kind == "session.end":
        feed.closed_at = at
        feed.stop_reason = redact(item.get("reason") or "unknown")[:120]
        if feed.active_turn is not None:
            row.telemetry_error = "Generation ended with an incomplete turn"
    if seq != feed.last_seq + 1:
        row.telemetry_error = "Gap in ACP event sequence"
    feed.last_event_at = at
    feed.last_seq = seq
    feed.emitter = emitter
