"""Read usage without loading request bodies or a project's full ledger into RAM."""

import time
from concurrent.futures import Future
from threading import Lock

from sqlalchemy import and_, case, func, or_, select

from .gitops import redact
from .models import Attempt, Event, Task, Usage, UsageFeed
from .pricing import CACHE_READ_REPORTED, estimate

MEASURED = and_(Usage.input_tokens.is_not(None), Usage.output_tokens.is_not(None))
READ_MEASURED = and_(MEASURED, CACHE_READ_REPORTED)
TEAM = Usage.final_evaluation.is_(False)
TOKENS = Usage.input_tokens + Usage.output_tokens


def summed(expr, condition=MEASURED):
    return func.coalesce(func.sum(case((condition, expr), else_=0)), 0)


def plan_totals(db, plan):
    """Count all turns, including questions and retries, without summing cached input twice."""
    no_agent = (
        select(Event.id)
        .where(
            Event.attempt_id == Attempt.id,
            Event.project_id == plan.project_id,
            or_(
                and_(Event.kind == "attempt.requeued", Attempt.received_at.is_(None)),
                and_(
                    Event.kind == "optimization.baseline",
                    Event.detail["status"].as_string().in_(("failed", "cancelled")),
                ),
            ),
        )
        .correlate(Attempt)
        .exists()
    )
    missing = or_(
        Attempt.telemetry_error.is_not(None),
        and_(Usage.id.is_not(None), ~MEASURED),
        and_(
            Attempt.runtime != "checks",
            Attempt.started_at.is_not(None),
            or_(Usage.id.is_(None), Attempt.status.in_(("running", "unknown"))),
            ~no_agent,
        ),
    )
    row = db.execute(
        select(
            func.count(Attempt.id.distinct()).label("attempts"),
            summed(1).label("measured"),
            summed(TOKENS).label("tokens"),
            summed(1, READ_MEASURED).label("reads"),
            summed(Usage.cached_tokens, READ_MEASURED).label("cached"),
            summed(1, missing).label("missing"),
        )
        .select_from(Attempt)
        .join(Task, Task.id == Attempt.task_id)
        .outerjoin(
            Usage,
            and_(
                Usage.attempt_id == Attempt.id,
                Usage.project_id == plan.project_id,
                Usage.run_id == plan.run_id,
                TEAM,
                or_(Usage.generation.is_(None), Usage.generation == Attempt.generation),
            ),
        )
        .where(
            Task.plan_id == plan.id,
            Task.project_id == plan.project_id,
            Attempt.project_id == plan.project_id,
            Attempt.run_id == plan.run_id,
        )
    ).one()
    return dict(
        attempts=row.attempts,
        tokens=int(row.tokens) if row.measured else None,
        cached=int(row.cached) if row.reads else None,
        partial=bool(row.missing),
        partial_cache=bool(row.reads and row.reads < row.measured),
    )


class InFlightReports:
    """Share an in-flight read per API process. Never retain a finished report."""

    def __init__(self):
        self.lock = Lock()
        self.pending = {}

    def read(self, key, compute):
        with self.lock:
            ongoing = self.pending.get(key)
            if ongoing is None:
                future = self.pending[key] = Future()
        if ongoing is not None:
            return ongoing.result()
        try:
            result = compute()
        except BaseException as exc:
            future.set_exception(exc)
            raise
        else:
            future.set_result(result)
            return result
        finally:
            with self.lock:
                self.pending.pop(key)


def attribution(db, project_id, scope):
    fields = [
        Usage.provider,
        Usage.agent,
        Usage.model,
        Usage.attempt_id,
        Usage.generation,
        Usage.final_evaluation,
    ]
    query = (
        select(
            *fields,
            func.count(),
            func.count(Usage.input_tokens),
            summed(Usage.input_tokens),
            summed(Usage.output_tokens),
            summed(Usage.cached_tokens),
            summed(1, READ_MEASURED),
            func.max(Usage.created_at),
        )
        .where(*scope)
        .group_by(*fields)
        .order_by(
            func.max(Usage.created_at).desc(),
            Usage.attempt_id,
            Usage.provider,
            Usage.model,
            Usage.agent,
            Usage.generation,
            Usage.final_evaluation,
        )
        .limit(101)
    )
    # Resolve task IDs only for the 101 visible groups, not the entire ledger.
    rows = db.execute(query).all()
    ids = {row.attempt_id for row in rows if row.attempt_id}
    tasks = (
        dict(
            db.execute(
                select(Attempt.id, Attempt.task_id).where(
                    Attempt.project_id == project_id, Attempt.id.in_(ids)
                )
            ).all()
        )
        if ids
        else {}
    )
    groups = []
    for (
        provider,
        agent,
        model,
        attempt,
        generation,
        final,
        records,
        measured,
        inputs,
        outputs,
        cache,
        cached_records,
        last,
    ) in rows:
        groups.append(
            dict(
                provider=redact(provider or "unknown"),
                agent=redact(agent),
                model=redact(model),
                attempt_id=attempt,
                generation=generation,
                task_id=tasks.get(attempt),
                final_evaluation=bool(final),
                requests=records,
                measured=measured,
                input=int(inputs) if measured else None,
                output=int(outputs) if measured else None,
                cached=int(cache) if cached_records else None,
                cached_records=int(cached_records),
                last_at=last,
            )
        )
    return groups


def timeseries(db, scope, start, step):
    bucket = func.floor(Usage.created_at / step)
    query = (
        select(
            bucket,
            func.sum(Usage.input_tokens),
            func.sum(Usage.output_tokens),
            func.count(),
            summed(TOKENS, Usage.final_evaluation.is_(True)),
        )
        .where(*scope, MEASURED, Usage.created_at >= start)
        .group_by(bucket)
        .order_by(bucket.desc())
        .limit(1441)
    )
    return [
        dict(at=int(at) * step, input=int(inputs), output=int(outputs), requests=n, final=int(final))
        for at, inputs, outputs, n, final in reversed(db.execute(query).all())
    ]


def sources(db, project_id, run_id, attempt_id):
    query = select(UsageFeed).where(UsageFeed.project_id == project_id)
    if run_id:
        query = query.where(UsageFeed.run_id == run_id)
    if attempt_id:
        query = query.where(UsageFeed.attempt_id == attempt_id)
    feeds = db.scalars(query.order_by(UsageFeed.observed_at.desc()).limit(50))
    return [
        dict(
            source_id=feed.source_id,
            state=feed.state,
            at=feed.observed_at,
            snapshot=feed.snapshot,
            lines=feed.line,
            attempt_id=feed.attempt_id,
        )
        for feed in feeds
    ]


def report(db, project_id, run_id=None, *, attempt_id=None, window_minutes=0, include_efficiency=False):
    now = time.time()
    start = now - window_minutes * 60 if window_minutes else None
    scope = [Usage.project_id == project_id, Usage.created_at <= now]
    attempts = [Attempt.project_id == project_id, Attempt.telemetry_error.is_not(None)]
    if run_id:
        scope.append(Usage.run_id == run_id)
        attempts.append(Attempt.run_id == run_id)
    if attempt_id:
        scope.append(Usage.attempt_id == attempt_id)
        attempts.append(Attempt.id == attempt_id)
    if start is not None:
        scope.append(Usage.created_at >= start)
        attempts.append(func.coalesce(Attempt.ended_at, Attempt.heartbeat_at, Attempt.created_at) >= start)
    extra = []
    if include_efficiency:
        from . import efficiency

        extra = efficiency.counters()
    burn_window = min(5, window_minutes or 5)
    recent = and_(MEASURED, TEAM, Usage.created_at >= now - burn_window * 60)
    row = db.execute(
        select(
            func.count(Usage.id).label("requests"),
            summed(1).label("measured"),
            summed(1, Usage.attempt_id.is_(None)).label("unattributed"),
            summed(Usage.input_tokens).label("inputs"),
            summed(Usage.output_tokens).label("outputs"),
            summed(Usage.cached_tokens).label("cached"),
            summed(Usage.cache_creation_tokens).label("written"),
            summed(Usage.reasoning_tokens).label("reasoning"),
            summed(1, READ_MEASURED).label("cached_records"),
            summed(1, and_(MEASURED, Usage.cache_creation_tokens.is_not(None))).label("written_records"),
            summed(1, and_(MEASURED, Usage.reasoning_tokens.is_not(None))).label("reasoning_records"),
            summed(TOKENS, and_(MEASURED, TEAM)).label("budget"),
            summed(TOKENS, recent).label("recent_tokens"),
            summed(1, recent).label("recent_count"),
            func.max(Usage.created_at).label("last"),
            *extra,
        )
        .select_from(Usage)
        .where(*scope)
    ).one()
    count = int(row.measured)
    missing = row.requests - count
    total = int(row.inputs) + int(row.outputs)
    partial = db.scalar(select(func.count()).select_from(Attempt).where(*attempts))
    feeds = sources(db, project_id, run_id, attempt_id)
    degraded = any(
        f["state"] != "ready" or (f["snapshot"] and f["snapshot"]["state"] != "matched") for f in feeds
    )
    groups = attribution(db, project_id, scope)
    chart_start = start if start is not None else now - 86400
    step = 3600 if window_minutes > 1440 else 60
    cost = estimate(db, scope, count)
    result = {
        "partial_attempts": partial,
        "measurement_unit": "usage-record",
        "source": "recorded-usage",
        "available": bool(count),
        "coverage": "unknown" if not count else "partial" if missing or partial or degraded else "measured",
        "observed_at": now,
        "window_start": start,
        "window_minutes": window_minutes,
        "last_record_at": row.last,
        "requests": row.requests,
        "measured_requests": count,
        "missing_usage": missing,
        "unattributed_requests": int(row.unattributed),
        "input_tokens": int(row.inputs),
        "output_tokens": int(row.outputs),
        "cached_tokens": int(row.cached) if row.cached_records else None,
        "cache_creation_tokens": int(row.written) if row.written_records else None,
        "reasoning_tokens": int(row.reasoning) if row.reasoning_records else None,
        "component_records": {
            "cached": int(row.cached_records),
            "written": int(row.written_records),
            "reasoning": int(row.reasoning_records),
        },
        "total_tokens": total,
        "budget_tokens": int(row.budget),
        "final_tokens": total - int(row.budget),
        "burn_per_minute": int(row.recent_tokens) / burn_window if row.recent_count else None,
        "burn_window_minutes": burn_window,
        "feeds": feeds,
        "groups": groups[:100],
        "groups_truncated": len(groups) > 100,
        "buckets": timeseries(db, scope, chart_start, step),
        "bucket_seconds": step,
        "chart_start": chart_start,
        "cost": cost,
        "cost_reason": "Estimated from versioned rates"
        if cost
        else "Missing matching prices or required cache counters",
    }
    if include_efficiency:
        result["efficiency"] = efficiency.report(
            db,
            scope,
            project_id,
            run_id,
            attempt_id,
            start,
            now,
            usage=row,
            cost=cost,
            degraded=partial or degraded,
        )
    return result
