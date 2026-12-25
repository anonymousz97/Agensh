"""Replay-safe import of normalized Agensh ledger records and native Codex usage."""

import time
from pathlib import Path

from sqlalchemy import select

from .models import Attempt, Usage
from .pricing import quote


def count(value):
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2_000_000_000
        else None
    )


def record(
    db,
    project_id,
    key,
    raw,
    attempt_id=None,
    *,
    source_id=None,
    position=None,
    request_id=None,
    provider=None,
):
    if db.scalar(select(Usage.id).where(Usage.project_id == project_id, Usage.source_key == key)):
        return False
    usage = raw.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    counters = {
        k: count(usage.get(k))
        for k in (
            "input_tokens",
            "output_tokens",
            "cached_input_tokens",
            "cache_creation_input_tokens",
            "reasoning_tokens",
        )
        if k in usage
    }
    inputs, outputs = counters.get("input_tokens"), counters.get("output_tokens")
    cached = counters.get("cached_input_tokens") or 0
    written = counters.get("cache_creation_input_tokens") or 0
    reasoning = counters.get("reasoning_tokens") or 0
    if (
        inputs is None
        or outputs is None
        or None in counters.values()
        or cached + written > inputs
        or reasoning > outputs
    ):
        inputs = outputs = None
        cached = 0
    attempt = db.get(Attempt, attempt_id) if attempt_id else None
    if attempt_id and (attempt is None or attempt.project_id != project_id):
        raise ValueError("Usage attempt belongs to another project")
    timestamp = raw.get("ts")
    if type(timestamp) not in (int, float) or not 0 <= timestamp < 253402300800:
        timestamp = time.time()
    row = Usage(
        project_id=project_id,
        attempt_id=attempt_id,
        run_id=attempt.run_id if attempt else None,
        generation=attempt.generation if attempt else None,
        source_key=key,
        source_id=source_id,
        source_position=position,
        request_id=request_id,
        provider=provider or ("codex" if attempt else "proxy"),
        agent=str(raw.get("agent") or "unattributed")[:120],
        model=str(raw.get("model") or "unknown")[:120],
        input_tokens=inputs,
        output_tokens=outputs,
        cached_tokens=cached,
        reasoning_tokens=counters.get("reasoning_tokens"),
        cache_creation_tokens=counters.get("cache_creation_input_tokens"),
        raw_usage=counters or None,
        final_evaluation=attempt is None and raw.get("agent") == "final-evaluation",
        created_at=float(timestamp),
    )
    if inputs is not None:
        row.price_id = quote(db, row.provider, row.model, row.created_at)
    db.add(row)
    db.flush()
    return True


def import_ledger(db, project_id, path: Path, source_id: str, **options):
    from .ledger import ingest_file

    return ingest_file(db, project_id, path, source_id, **options)


def usage_report(db, project_id, run_id=None, *, attempt_id=None, window_minutes=0, include_efficiency=False):
    from .usage_queries import report

    return report(
        db,
        project_id,
        run_id,
        attempt_id=attempt_id,
        window_minutes=window_minutes,
        include_efficiency=include_efficiency,
    )
