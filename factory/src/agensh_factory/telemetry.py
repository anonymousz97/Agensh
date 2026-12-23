"""Replay-safe import of normalized Agensh ledger records and native Codex usage."""

import json
import time
from collections import defaultdict
from pathlib import Path

from sqlalchemy import func, select

from .models import Attempt, Usage


def count(value):
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2_000_000_000
        else None
    )


def record(db, project_id, key, raw, attempt_id=None):
    if db.scalar(select(Usage.id).where(Usage.project_id == project_id, Usage.source_key == key)):
        return False
    usage = raw.get("usage") or {}
    attempt = db.get(Attempt, attempt_id) if attempt_id else None
    if attempt_id and (attempt is None or attempt.project_id != project_id):
        raise ValueError("Usage attempt belongs to another project")
    row = Usage(
        project_id=project_id,
        attempt_id=attempt_id,
        run_id=attempt.run_id if attempt else None,
        source_key=key,
        agent=str(raw.get("agent") or "unattributed")[:120],
        model=str(raw.get("model") or "unknown")[:120],
        input_tokens=count(usage.get("input_tokens")),
        output_tokens=count(usage.get("output_tokens")),
        cached_tokens=count(usage.get("cached_input_tokens")) or 0,
        final_evaluation=raw.get("agent") == "final-evaluation",
        created_at=float(raw.get("ts") or time.time()),
    )
    db.add(row)
    db.flush()
    return True


def import_ledger(db, project_id, path: Path, source_id: str):
    """Operator CLI import. Source ID must remain stable across re-imports, change for a new file generation."""
    added = 0
    with path.open() as stream:
        for index, line in enumerate(stream):
            if index >= 1_000_000 or len(line) > 1_000_000:
                raise ValueError("Ledger import exceeds limits; split the source")
            try:
                raw = json.loads(line)
            except ValueError:
                continue
            if isinstance(raw, dict):
                added += record(db, project_id, f"{source_id}:{index}", raw)
    return added


def usage_report(db, project_id, run_id=None):
    rows = list(
        db.scalars(
            select(Usage).where(Usage.project_id == project_id, *([Usage.run_id == run_id] if run_id else []))
        )
    )
    groups, buckets = {}, defaultdict(lambda: {"input": 0, "output": 0, "requests": 0})
    measured = [r for r in rows if r.input_tokens is not None and r.output_tokens is not None]
    for row in measured:
        key = (row.agent, row.model)
        group = groups.setdefault(
            key, {"agent": row.agent, "model": row.model, "input": 0, "output": 0, "cached": 0}
        )
        group["input"] += row.input_tokens
        group["output"] += row.output_tokens
        group["cached"] += row.cached_tokens
        bucket = buckets[int(row.created_at // 60) * 60]
        bucket["input"] += row.input_tokens
        bucket["output"] += row.output_tokens
        bucket["requests"] += 1
    budget = sum(r.input_tokens + r.output_tokens for r in measured if not r.final_evaluation)
    now = time.time()
    recent = [r for r in measured if not r.final_evaluation and r.created_at >= now - 300]
    return {
        "partial_attempts": db.scalar(
            select(func.count())
            .select_from(Attempt)
            .where(
                Attempt.project_id == project_id,
                Attempt.telemetry_error.is_not(None),
                *([Attempt.run_id == run_id] if run_id else []),
            )
        ),
        "measurement_unit": "usage-record",
        "source": "recorded-usage",
        "available": bool(rows),
        "observed_at": now,
        "last_record_at": max((r.created_at for r in rows), default=None),
        "requests": len(rows),
        "measured_requests": len(measured),
        "missing_usage": len(rows) - len(measured),
        "unattributed_requests": sum(r.attempt_id is None for r in rows),
        "input_tokens": sum(r.input_tokens for r in measured),
        "output_tokens": sum(r.output_tokens for r in measured),
        "cached_tokens": sum(r.cached_tokens for r in measured),
        "budget_tokens": budget,
        "burn_per_minute": sum(r.input_tokens + r.output_tokens for r in recent) / 5,
        "burn_window_minutes": 5,
        "groups": list(groups.values()),
        "buckets": [{"at": at, **values} for at, values in sorted(buckets.items())][-1440:],
        "cost": None,
        "cost_reason": "No pricing configured; tokens are measured, money is unavailable",
    }
