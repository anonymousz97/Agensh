"""Bounded, transactional JSONL ingestion. Snapshots are observations, never debit rows."""

import hashlib
import json
import os
import re
import stat
import time

from sqlalchemy import func, select

from .models import Attempt, Project, Usage, UsageFeed
from .telemetry import record

MAX_LINE = 1024 * 1024
BATCH = 1000


def feed_for(db, project_id, source_id):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}", source_id):
        raise ValueError("Invalid usage source ID")
    if db.get(Project, project_id, with_for_update=True) is None:
        raise ValueError("Unknown project")
    feed = db.get(UsageFeed, (project_id, source_id), with_for_update=True)
    if not feed:
        feed = UsageFeed(project_id=project_id, source_id=source_id)
        db.add(feed)
        db.flush()
    if feed.source_id != source_id:
        raise ValueError("Use the original source ID including letter case")
    feed.observed_at = time.time()
    return feed


def fingerprint(stream, offset):
    descriptor = stream if isinstance(stream, int) else stream.fileno()
    # Two bounded read-back samples detect copy-truncate followed by fast regrowth.
    size = min(offset, 4096)
    return hashlib.sha256(
        os.pread(descriptor, size, 0) + os.pread(descriptor, size, offset - size)
    ).hexdigest()


def binding(attempt):
    return {field: getattr(attempt, field) for field in ("project_id", "task_id", "run_id", "generation")} | {
        "attempt_id": attempt.id
    }


def validate_binding(db, feed, attempt_id, generation):
    if not attempt_id and not generation and not feed.attempt_id:
        return None
    if not attempt_id or not generation:
        raise ValueError("Bind both the attempt and generation for this feed")
    row = db.get(Attempt, attempt_id)
    if (
        not row
        or row.project_id != feed.project_id
        or row.generation != generation
        or not row.run_id
        or feed.attempt_id
        and (feed.attempt_id != row.id or feed.generation != generation)
        or feed.line
        and not feed.attempt_id
    ):
        raise ValueError("Stale, changed or cross-project usage binding")
    feed.attempt_id, feed.generation, feed.run_id = row.id, row.generation, row.run_id
    return binding(row)


def ingest_file(db, project_id, path, source_id, *, attempt_id=None, generation=None):
    feed = feed_for(db, project_id, source_id)
    expected = validate_binding(db, feed, attempt_id, generation)
    try:
        stream = os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb")
    except OSError:
        feed.state = "unavailable"
        return 0
    added = 0
    with stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            feed.state = "unavailable"
            return 0
        identity = f"{info.st_dev}:{info.st_ino}"
        if feed.identity and (
            feed.identity != identity
            or feed.offset > info.st_size
            or feed.guard != fingerprint(stream, feed.offset)
        ):
            feed.state = "rotated"
            return 0
        feed.identity = identity
        stream.seek(feed.offset)
        feed.state = "ready"
        for _ in range(BATCH):
            line = stream.readline(MAX_LINE + 1)
            if not line:
                break
            if len(line) > MAX_LINE:
                feed.state = "oversized"
                break
            if not line.endswith(b"\n"):
                feed.state = "partial"
                break
            try:
                item = json.loads(line)
            except (ValueError, RecursionError):
                item = None
            raw = item if isinstance(item, dict) else {}
            verified = expected is not None and raw.get("factory") == expected
            if not verified and (expected or "factory" in raw):
                # Preserve a project debit for an untrusted row. It cannot claim an
                # evaluation exemption or any other worker's run.
                raw = {**raw, "agent": "unattributed"}
            request = raw.get("request_id")
            if not isinstance(request, str) or not re.fullmatch("[a-f0-9]{32}", request):
                request = None
            # Pre-upgrade ledgers retain the exact original source-id:line key.
            key = f"proxy-request:{request}" if request else f"{source_id}:{feed.line}"
            added += record(
                db,
                project_id,
                key,
                raw,
                attempt_id if verified and raw.get("agent") != "final-evaluation" else None,
                source_id=source_id,
                position=feed.offset,
                request_id=request,
                provider="proxy",
            )
            feed.line += 1
            feed.offset += len(line)
        else:
            if stream.peek(1):
                feed.state = "catching_up"
        feed.guard = fingerprint(stream, feed.offset)
    return added


def observe_snapshot(db, project_id, source_id, snapshot):
    feed = feed_for(db, project_id, source_id)
    agents = snapshot.get("agents") if isinstance(snapshot, dict) else None
    if not isinstance(agents, dict):
        raise ValueError("Expected a usage snapshot with agents")
    requests = team = final = 0
    for agent, values in agents.items():
        if not isinstance(values, dict):
            raise ValueError("Expected per-agent counters")
        counters = [values.get(k) for k in ("requests", "input_tokens", "output_tokens")]
        if any(type(v) is not int or not 0 <= v <= 2**63 - 1 for v in counters):
            raise ValueError("Invalid snapshot counters")
        requests += counters[0]
        if agent == "final-evaluation":
            final += sum(counters[1:])
        else:
            team += sum(counters[1:])
    previous = feed.snapshot or {}
    ledger_count, ledger_tokens = db.execute(
        select(
            func.count(Usage.id), func.coalesce(func.sum(Usage.input_tokens + Usage.output_tokens), 0)
        ).where(Usage.project_id == project_id, Usage.source_id == source_id)
    ).one()
    state = "matched" if (requests, team + final) == (ledger_count, ledger_tokens) else "unmatched"
    if (
        requests < previous.get("requests", 0)
        or team < previous.get("team_tokens", 0)
        or final < previous.get("final_tokens", 0)
    ):
        state = "reset"
    feed.snapshot = dict(requests=requests, team_tokens=team, final_tokens=final, state=state, at=time.time())
    return feed.snapshot
