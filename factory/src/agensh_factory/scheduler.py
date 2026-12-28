"""Fair single-host admissions. Each claim runs under the control and project locks."""

import time
from collections import Counter

from sqlalchemy import case, func, select

from . import availability, quota
from .budget import Budgets, allocation
from .domain import audit, worker_harness
from .leases import claim, free_slot
from .models import Allocation, Attempt, Run, Task
from .repairs import AGENTS, can_assign, model_block


def candidates(db):
    # A blocked run must not hide a later eligible queue. Each tuple has the
    # same controls, so only its first candidate needs to be considered.
    priority = case(
        (Attempt.created_at <= time.time() - 300, 0),
        (Task.priority == "urgent", 1),
        (Task.priority == "high", 2),
        (Task.priority == "normal", 3),
        else_=4,
    )
    first = (
        select(
            Attempt.id,
            Attempt.project_id,
            Attempt.created_at,
            priority.label("priority"),
            func.row_number()
            .over(
                partition_by=(
                    Attempt.project_id,
                    Attempt.run_id,
                    Attempt.runtime,
                    Attempt.agent_role,
                    Attempt.agent_profile["model"].as_string(),
                    Attempt.agent_profile["effort"].as_string(),
                    Attempt.agent_profile["max_concurrency"].as_integer(),
                ),
                order_by=(priority, Attempt.created_at, Attempt.id),
            )
            .label("position"),
        )
        .join(Task, Task.id == Attempt.task_id)
        .where(Attempt.status == "queued", Attempt.cancel_requested.is_(False))
        .subquery()
    )
    return db.scalars(
        select(first.c.id)
        .outerjoin(Allocation, Allocation.project_id == first.c.project_id)
        .where(first.c.position == 1)
        .order_by(
            func.coalesce(Allocation.last_dispatch_at, 0), first.c.priority, first.c.created_at, first.c.id
        )
    )


class Admission:
    def __init__(self, db, capacity, settings=None):
        self.db = db
        self.budgets = Budgets(db)
        self.quotas = quota.Quotas(db)
        self.capacity = capacity
        self.settings = settings
        self.needs_probe = False
        self.slot = free_slot(db, capacity)
        self.projects = Counter()
        self.runs = Counter()
        self.roles = Counter()
        self.fenced = set()
        self.unknown_slot = False
        for pid, rid, state, slot, role in db.execute(
            select(
                Attempt.project_id, Attempt.run_id, Attempt.status, Attempt.slot, Attempt.agent_role
            ).where(Attempt.status.in_(["running", "unknown"]))
        ):
            self.projects[pid] += 1
            self.runs[rid] += 1
            self.roles[pid, role] += 1
            if state == "unknown":
                self.fenced.add(pid)
            if slot is None or not 1 <= slot <= capacity:
                self.unknown_slot = True

    def reason(self, row, *, observe=False):
        if row.cancel_requested:
            return "cancelling"
        if self.budgets.factory.paused:
            return "factory_paused"
        if self.unknown_slot or row.project_id in self.fenced:
            return "recovery"
        if self.slot is None:
            return "host_capacity"
        policy = allocation(self.db, row.project_id)
        if policy.max_workers and self.projects[row.project_id] >= policy.max_workers:
            return "project_capacity"
        run = self.db.get(Run, row.run_id) if row.run_id else None
        if row.run_id and (
            not run
            or run.project_id != row.project_id
            or run.state != "running"
            or run.desired_state != "running"
        ):
            return "run_inactive"
        if (
            (row.repair or row.flow)
            and row.runtime == "codex"
            and not run
            and worker_harness(self.db)[1] is not True
        ):
            return "harness_unavailable"
        if run and self.runs[run.id] >= run.workers:
            return "run_capacity"
        limit = (row.agent_profile or {}).get("max_concurrency")
        if limit and self.roles[row.project_id, row.agent_role] >= limit:
            return "role_capacity"
        amount = quota.amount(policy, run, row.runtime, quota.pool_for(self.db, run))
        waiting = availability.hold(self.db, row, run) or self.quotas.hold(row, run, amount)
        if observe:
            availability.observe(self.db, row, waiting)
        if waiting:
            if waiting["reason"] == "provider_check":
                self.needs_probe = True
            return waiting["reason"]
        level = self.budgets.blocked(policy, run, amount)
        return level + "_budget" if level else None

    def next(self):
        if self.slot is None or self.unknown_slot or self.budgets.factory.paused:
            return None
        for attempt_id in candidates(self.db):
            row = self.db.get(Attempt, attempt_id, with_for_update=True, populate_existing=True)
            if row.status != "queued":
                continue
            run = self.db.get(Run, row.run_id) if row.run_id else None
            if row.runtime in AGENTS:
                event = "repair" if row.repair else "attempt"
                if self.settings and not can_assign(self.db, self.settings, row.project_id, row.requested_by):
                    row.cancel_requested = True
                    row.error = "The assigning operator no longer has project access"
                    audit(self.db, row.project_id, event + ".permission_revoked", "runner", attempt_id=row.id)
                    continue
                if blocked := model_block(self.db, row, run):
                    row.cancel_requested, row.error = True, blocked
                    audit(self.db, row.project_id, event + ".skipped", "runner", {"reason": blocked}, row.id)
                    continue
            if self.reason(row, observe=True):
                continue
            policy = allocation(self.db, row.project_id, create=True)
            row.reservation_tokens = quota.amount(policy, run, row.runtime, quota.pool_for(self.db, run))
            if claim(self.db, row, self.slot):
                quota.grant(self.db, row, run)
                policy.last_dispatch_at = row.started_at
                return row
        return None
