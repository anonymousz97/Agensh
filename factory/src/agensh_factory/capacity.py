"""Worker resource measurements sampled outside the claim transaction, projected by project."""

import threading
import time

from fastapi import Query
from sqlalchemy import LargeBinary, and_, case, cast, func, select

from .budget import allocation
from .container_stats import report as container_report
from .domain import get_project
from .models import Attempt, SessionTrace, WorkerSnapshot
from .process_stats import sample_groups
from .runs import scoped_run
from .scheduler import Admission


class Processes:
    """Track only process handles created by this worker. Never follow a PID from an old archive."""

    def __init__(self):
        self.lock = threading.Lock()
        self.groups = {}
        self.last = None
        self.observed_at = 0

    def add(self, attempt_id, generation, process):
        with self.lock:
            self.groups[attempt_id] = (generation, process)

    def remove(self, attempt_id, process):
        with self.lock:
            if attempt_id in self.groups and self.groups[attempt_id][1] is process:
                self.groups.pop(attempt_id)

    def observe(self):
        now = time.time()
        with self.lock:
            current = self.groups.copy()
        if current == self.last and now - self.observed_at < (3 if current else 12):
            return None
        targets = {aid: p.pid for aid, (_, p) in current.items() if p.poll() is None}
        results = sample_groups(targets) if targets else {}
        self.observed_at = now
        self.last = current
        with self.lock:
            samples = {
                aid: dict(generation=g, metrics=results[aid])
                for aid, (g, p) in current.items()
                if aid in results and p.poll() is None and self.groups.get(aid) == (g, p)
            }
        return WorkerSnapshot(id=1, observed_at=now, samples=samples)


def fresh(value, now):
    return value is not None and 0 <= now - value < 15


def session_observed(row, trace):
    return bool(trace and trace.last_seq and row.native_session and not row.telemetry_error)


def distinct_id(value):
    # Opaque IDs must not use MySQL's case- and accent-insensitive text collation.
    return func.count(cast(value, LargeBinary).distinct())


def report(db, project_id, run_id, capacity):
    get_project(db, project_id)
    scope = [Attempt.project_id == project_id]
    if run_id:
        scoped_run(db, project_id, run_id)
        scope.append(Attempt.run_id == run_id)
    scheduler = Admission(db, capacity)
    policy = allocation(db, project_id)
    snapshot = db.get(WorkerSnapshot, 1)
    live = db.execute(
        select(Attempt, SessionTrace)
        .outerjoin(
            SessionTrace,
            and_(SessionTrace.attempt_id == Attempt.id, SessionTrace.generation == Attempt.generation),
        )
        .where(*scope, Attempt.status.in_(["running", "unknown"]))
        .order_by(Attempt.slot, Attempt.id)
    ).all()
    # A concurrent renewal can commit while these rows are being read.
    now = time.time()
    online = fresh(scheduler.budgets.factory.runner_heartbeat, now)
    usable = snapshot and fresh(snapshot.observed_at, now) and online
    slots = []
    active_threads = set()
    confirmed = online
    runtimes = ("agensh", "codex", "antigravity")
    for item, trace in live:
        sample = snapshot.samples.get(item.id) if usable else None
        health = (
            "unknown"
            if item.status == "unknown"
            else "active"
            if online and fresh(item.heartbeat_at, now)
            else "stale"
        )
        if item.runtime in runtimes:
            # An attempt may retain its slot for checks after the native process exits.
            if not trace or not trace.closed_at:
                if health != "active" or not session_observed(item, trace):
                    confirmed = False
                else:
                    active_threads.add(item.native_session)
        metrics = None
        if health == "active" and sample and item.generation and sample["generation"] == item.generation:
            metrics = sample["metrics"]
        slots.append(
            dict(
                id=item.id,
                number=item.slot,
                generation=item.generation,
                health=health,
                resources=metrics,
                sampled_at=snapshot.observed_at if metrics else None,
                heartbeat_at=item.heartbeat_at,
                lease_until=item.lease_until,
            )
        )
    agent = Attempt.runtime.in_(runtimes)
    counts = (
        db.execute(
            select(
                func.count().label("attempts"),
                distinct_id(Attempt.generation).label("generations"),
                distinct_id(case((agent, Attempt.native_session))).label("observed"),
                func.count(
                    # Older generations predate the receiver timestamp. Count the
                    # assignment gap without treating it as a confirmed session.
                    case((and_(agent, Attempt.generation.is_not(None), Attempt.native_session.is_(None)), 1))
                ).label("missing_identity"),
                *[
                    func.count(case((Attempt.status == state, 1))).label(state)
                    for state in ("running", "queued", "unknown")
                ],
            ).where(*scope)
        )
        .one()
        ._asdict()
    )
    waiting = db.scalars(
        select(Attempt)
        .where(*scope, Attempt.status == "queued")
        .order_by(Attempt.created_at, Attempt.id)
        .limit(50)
    )
    reasons = [
        dict(id=row.id, reason=(scheduler.reason(row) or "next_turn") if online else "offline")
        for row in waiting
    ]
    return dict(
        online=online,
        observed_at=now,
        heartbeat_at=scheduler.budgets.factory.runner_heartbeat,
        host_limit=capacity,
        project_limit=min(capacity, policy.max_workers or capacity),
        project_active=scheduler.projects[project_id],
        slots=slots,
        containers=container_report(db, project_id, run_id, online, now),
        sessions=dict(
            observed=counts.pop("observed"),
            missing_identity=counts.pop("missing_identity"),
            open=len(active_threads) if confirmed else None,
        ),
        counts=counts,
        waiting=reasons,
        truncated=counts["queued"] > len(reasons),
    )


def register_capacity(app, DB, USER, settings):
    @app.get("/api/projects/{project_id}/capacity")
    def capacity_report(
        project_id: str,
        run_id: str | None = Query(default=None, min_length=1, max_length=32),
        db=DB,
        user=USER,
    ):
        return report(db, project_id, run_id, settings.max_workers)
