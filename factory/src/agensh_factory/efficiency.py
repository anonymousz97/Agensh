"""Bounded, team-only usage aggregates for the operator's Token burn view."""

from decimal import Decimal

from sqlalchemy import LargeBinary, and_, case, cast, func, literal, or_, select, true, union_all
from sqlalchemy.orm import aliased

from .gitops import redact
from .models import Attempt, Event, Membership, Project, Task, Usage
from .optimization import WARNINGS
from .pricing import estimate
from .usage_queries import MEASURED, READ_MEASURED, TEAM, TOKENS, summed

# https://learn.chatgpt.com/docs/pricing • Codex Standard equivalent, not a bill.
# Twice the credits per million tokens, preserving half-credit rates as integers.
RATE_VERSION = "2026-12-25"
STANDARD = {"gpt-6.3-astra": (400, 20, 2000), "gpt-6.2-sol": (100, 5, 500)}
SIGNALS = (
    "optimization.baseline",
    "acp.optimization.warning",
    "codex.optimization.warning",
    "optimization.repeated_failure",
)


def counters():
    """Add team and rate counters to the existing usage scan only when requested."""
    known = and_(TEAM, READ_MEASURED)
    columns = [
        summed(1, TEAM).label("team_records"),
        summed(1, and_(TEAM, MEASURED)).label("team_measured"),
        summed(1, known).label("team_cache"),
        summed(Usage.input_tokens, known).label("known_input"),
        summed(Usage.cached_tokens, known).label("team_cached"),
    ]
    # Match the observed identifiers byte for byte, even under MySQL's accent-insensitive collation.
    codex = cast(Usage.provider, LargeBinary) == b"codex"
    for index, (model, (fresh, read, output)) in enumerate(STANDARD.items()):
        applies = and_(codex, cast(Usage.model, LargeBinary) == model.encode(), known)
        units = (
            (Usage.input_tokens - Usage.cached_tokens) * fresh
            + Usage.cached_tokens * read
            + Usage.output_tokens * output
        )
        columns.extend(
            [summed(1, applies).label(f"priced_{index}"), summed(units, applies).label(f"units_{index}")]
        )
    return columns


def credits(usage):
    total = priced = 0
    rows = []
    for index, model in enumerate(STANDARD):
        records = int(getattr(usage, f"priced_{index}"))
        if not records:
            continue
        amount = int(getattr(usage, f"units_{index}"))
        rows.append(dict(model=model, records=records, credits=amount / 2_000_000))
        total += amount
        priced += records
    rows.sort(key=lambda r: (-r["credits"], r["model"]))
    return priced, total / 2_000_000 if priced else None, rows


def per_task_cost(priced, records, accepted):
    if not priced or priced["priced"] != records:
        return None
    parts = priced["estimates"]
    units = {p["currency"] for p in parts}
    if len(units) != 1:
        return None
    amount = sum(Decimal(p["amount"]) for p in parts) / accepted
    return dict(currency=parts[0]["currency"], amount=format(amount, ".12f").rstrip("0").rstrip(".") or "0")


def top_projects(db, user, since, now, current, current_tokens):
    """Authorize before limiting. This result must never be shared between different users."""
    total = func.sum(TOKENS)
    query = (
        select(Project.id, Project.name, total)
        .join(Usage, Usage.project_id == Project.id)
        .where(Project.id != current.id, TEAM, MEASURED, Usage.created_at <= now)
        .group_by(Project.id, Project.name)
        .order_by(total.desc(), Project.id)
        .limit(5)
    )
    if user is not None:
        query = query.join(Membership, Membership.project_id == Project.id).where(Membership.username == user)
    if since is not None:
        query = query.where(Usage.created_at >= since)
    # Reuse the exact total the caller was authorized to see, even if a usage
    # record with an earlier timestamp has since arrived for this project.
    candidates = [
        dict(id=pid, name=redact(name), tokens=int(tokens)) for pid, name, tokens in db.execute(query)
    ]
    if current_tokens is not None:
        candidates.append(dict(id=current.id, name=redact(current.name), tokens=current_tokens))
    return sorted(candidates, key=lambda r: (-r["tokens"], r["id"]))[:5]


def signals(db, project_id, run_id, attempt_id, start, now):
    query = (
        select(Event.created_at, Event.attempt_id, Event.kind, Event.detail)
        .join(Attempt, and_(Attempt.id == Event.attempt_id, Attempt.project_id == Event.project_id))
        .where(Event.project_id == project_id, Event.kind.in_(SIGNALS), Event.created_at <= now)
        .order_by(Event.created_at.desc(), Event.id.desc())
        .limit(10)
    )
    if start is not None:
        query = query.where(Event.created_at >= start)
    if run_id:
        query = query.where(Attempt.run_id == run_id)
    if attempt_id:
        query = query.where(Attempt.id == attempt_id)
    items = []
    for at, aid, kind, detail in db.execute(query):
        status = detail.get("status")
        allowed = {"passed", "failed", "cancelled"} if kind == "optimization.baseline" else WARNINGS
        if kind == "optimization.repeated_failure":
            allowed = {"repeated_failure"}
        if isinstance(status, str) and status in allowed:
            items.append(dict(at=at, attempt_id=aid, status=status))
    return items


def leaders(key, tokens, category):
    total = func.sum(tokens)
    return (
        select(literal(category).label("category"), key.label("key"), total.label("volume"))
        .where(key.is_not(None))
        .group_by(key)
        .order_by(total.desc(), key)
        .limit(5)
        .subquery()
    )


def outcomes(db, scope, project_id):
    # Reuse the same grouped ledger for the two rankings and the per-attempt totals.
    # An old attempt without a role may report more than one proxy agent.
    role = func.coalesce(Attempt.agent_role, Usage.agent)
    work = (
        select(
            Attempt.id,
            Attempt.task_id,
            Attempt.created_at,
            Attempt.started_at,
            Attempt.ended_at,
            Attempt.status,
            role.label("role"),
            func.sum(TOKENS).label("tokens"),
            func.count().label("records"),
        )
        .select_from(Usage)
        .outerjoin(Attempt, and_(Attempt.id == Usage.attempt_id, Attempt.project_id == Usage.project_id))
        .where(*scope, MEASURED)
        .group_by(Attempt.id, role)
        .cte("work")
    ).c
    ranked = union_all(
        select(leaders(work.task_id, work.tokens, "task")),
        select(leaders(work.role, work.tokens, "agent")),
    ).subquery()

    # A multi-record or multi-agent attempt contributes its duration only once.
    fields = (work.id, work.task_id, work.status, work.created_at, work.started_at, work.ended_at)
    totals = (
        select(*fields, func.sum(work.records).label("records"), func.sum(work.tokens).label("tokens"))
        .where(work.id.is_not(None))
        .group_by(*fields)
        .subquery()
    )
    a = totals.c
    earlier = aliased(Attempt)
    retried = (
        select(earlier.id)
        .where(
            earlier.project_id == project_id,
            earlier.task_id == a.task_id,
            # Exclude the current key before looking up runtime in the base table.
            earlier.id != a.id,
            earlier.runtime.in_(("agensh", "codex", "antigravity")),
            or_(
                earlier.created_at < a.created_at, and_(earlier.created_at == a.created_at, earlier.id < a.id)
            ),
        )
        .correlate(totals)
        .exists()
    )
    accepted = and_(a.status == "accepted", Task.accepted_attempt_id == a.id)
    elapsed = case((a.ended_at >= a.started_at, a.ended_at - a.started_at))
    summary = (
        select(
            func.sum(a.records).label("assigned"),
            func.count(case((accepted, a.task_id))).label("accepted"),
            summed(a.tokens, a.status == "failed").label("failed"),
            summed(a.tokens, a.status == "cancelled").label("cancelled"),
            summed(a.tokens, retried).label("retries"),
            func.count(elapsed).label("timed"),
            func.avg(elapsed).label("seconds"),
        )
        .select_from(totals)
        .outerjoin(Task, and_(Task.id == a.task_id, Task.project_id == project_id))
        .subquery()
    )
    # One summary row, up to ten leaders. Resolve titles only for the top five task IDs.
    rows = db.execute(
        select(summary, ranked)
        .select_from(summary.outerjoin(ranked, true()))
        .order_by(ranked.c.volume.desc(), ranked.c.key)
    ).all()
    ids = [r.key for r in rows if r.category == "task"]
    titles = (
        dict(
            db.execute(
                select(Task.id, Task.title).where(Task.project_id == project_id, Task.id.in_(ids))
            ).all()
        )
        if ids
        else {}
    )
    tasks, agents = [], []
    for row in rows:
        if row.category == "task" and row.key in titles:
            tasks.append(dict(id=row.key, name=redact(titles[row.key]), tokens=int(row.volume)))
        elif row.category == "agent":
            agents.append(dict(id=redact(row.key), name=redact(row.key), tokens=int(row.volume)))
    return rows[0], tasks, agents


def report(db, scope, project_id, run_id, attempt_id, start, now, *, usage, cost, degraded):
    scope = [*scope, TEAM]
    summary, tasks, agents = outcomes(db, scope, project_id)
    priced, equivalent, models = credits(usage)
    records, measured = int(usage.team_records), int(usage.team_measured)
    known = int(usage.known_input)
    cached = int(usage.team_cached) if usage.team_cache else None
    attributed = int(summary.assigned or 0)
    accepted_count = summary.accepted
    average = not degraded and records == measured == attributed and accepted_count > 0
    tokens = int(usage.budget) if measured else None
    # The original price aggregate can be reused unless it included final evaluation.
    if average and records != usage.requests:
        cost = estimate(db, scope, records)
    return dict(
        records=records,
        measured=measured,
        tokens=tokens,
        attempts_with_time=summary.timed,
        mean_seconds=float(summary.seconds) if summary.timed else None,
        cached_records=int(usage.team_cache),
        cached_tokens=cached,
        uncached_tokens=known - cached if cached is not None else None,
        cache_hit_rate=cached / known if known else None,
        attributed_records=attributed,
        failed_tokens=int(summary.failed) if attributed else None,
        cancelled_tokens=int(summary.cancelled) if attributed else None,
        retry_tokens=int(summary.retries) if attributed else None,
        accepted_tasks=accepted_count,
        tokens_per_accepted=tokens / accepted_count if average else None,
        rate_version=RATE_VERSION,
        priced_records=priced,
        credits=equivalent,
        credit_models=models,
        credits_per_accepted=equivalent / accepted_count if average and priced == records else None,
        cost_per_accepted=per_task_cost(cost, records, accepted_count) if average else None,
        top_tasks=tasks,
        top_agents=agents,
        signals=signals(db, project_id, run_id, attempt_id, start, now),
    )
