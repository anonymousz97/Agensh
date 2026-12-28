"""Token accounting for admission. In-flight forecasts are never reported as measured cost."""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, func, select

from .domain import Rejected
from .models import Allocation, Attempt, Control, Usage

Action = Literal["pause", "stop"]
Mode = Literal["soft", "strict"]
DENIED = "Strict budgets require verified input and output bounds. The selected runtime only supports soft admission."


def validate(mode, limit, reservation):
    if mode != "soft":
        raise Rejected(DENIED)
    if limit and reservation > limit:
        raise Rejected("Reservation exceeds the configured token limit")


def allocation(db, project_id, *, create=False):
    policy = db.get(Allocation, project_id)
    if policy is None:
        policy = Allocation(
            project_id=project_id,
            token_limit=0,
            reservation_tokens=0,
            on_exhaustion="pause",
            max_workers=0,
            version=0,
        )
        if create:
            db.add(policy)
    return policy


@dataclass(frozen=True)
class Balance:
    limit: int
    used: int
    reserved: int
    missing: int

    @property
    def exhausted(self):
        return bool(self.limit and self.used >= self.limit)

    def fits(self, reserve):
        if not self.limit:
            return True
        # A zero forecast is still a new admission and cannot use a full balance.
        return self.limit - self.used - self.reserved >= max(1, reserve)

    def public(self):
        remaining = self.limit - self.used - self.reserved if self.limit else None
        warning = None
        if self.exhausted:
            warning = "exhausted"
        elif remaining is not None and remaining <= 0:
            warning = "reserved"
        elif remaining is not None and remaining * 5 <= self.limit:
            warning = "near_limit"
        return dict(
            limit=self.limit,
            used=self.used,
            reserved=self.reserved,
            missing=self.missing,
            available=max(0, remaining) if remaining is not None else None,
            overage=max(0, self.used - self.limit) if self.limit else 0,
            warning=warning,
        )


def balance(db, limit, project_id=None, run_id=None):
    # A single LEFT JOIN over active leases bounds the live part by host capacity.
    # Unknown receivers keep their hold until reconciliation confirms they stopped.
    team = Usage.final_evaluation.is_(False)
    tokens = Usage.input_tokens + Usage.output_tokens
    measured = select(func.sum(tokens), func.count() - func.count(tokens)).where(team)
    holds = (
        select(Attempt.reservation_tokens, func.sum(tokens))
        .select_from(Attempt)
        .outerjoin(Usage, and_(Usage.attempt_id == Attempt.id, Usage.project_id == Attempt.project_id, team))
        .where(Attempt.status.in_(["running", "unknown"]), Attempt.reservation_tokens > 0)
        .group_by(Attempt.id, Attempt.reservation_tokens)
    )
    if project_id:
        measured = measured.where(Usage.project_id == project_id)
        holds = holds.where(Attempt.project_id == project_id)
    if run_id:
        measured = measured.where(Usage.run_id == run_id)
        holds = holds.where(Attempt.run_id == run_id)
    used, missing = db.execute(measured).one()
    reserved = sum(max(0, amount - int(spent or 0)) for amount, spent in db.execute(holds))
    return Balance(limit, int(used or 0), reserved, missing)


def forecast(policy, run, runtime):
    if runtime in ("checks", "sync"):
        return 0
    return max(policy.reservation_tokens, run.reservation_tokens if run else 0)


class Budgets:
    """Read each bounded scope once per admission transaction, under the runner lock."""

    def __init__(self, db):
        self.db = db
        self._balances = {}
        self.factory = db.get(Control, 1)

    def levels(self, policy, run=None):
        yield "factory", self.factory.token_limit, None, None
        yield "project", policy.token_limit, policy.project_id, None
        if run:
            yield "run", run.token_limit, policy.project_id, run.id

    def balances(self, policy, run=None, *, unlimited=False):
        for name, limit, pid, rid in self.levels(policy, run):
            if not limit and not unlimited:
                continue
            key = (pid, rid, limit)
            if key not in self._balances:
                self._balances[key] = balance(self.db, limit, pid, rid)
            yield name, self._balances[key]

    def blocked(self, policy, run, amount):
        return next((name for name, item in self.balances(policy, run) if not item.fits(amount)), None)

    def ensure_open(self, policy, run, runtime):
        amount = forecast(policy, run, runtime)
        for name, item in self.balances(policy, run):
            if item.exhausted:
                raise Rejected(f"{name.capitalize()} token budget exhausted")
            if item.limit - item.used < amount:
                raise Rejected(f"Reservation exceeds remaining {name} token budget")

    def decision(self, policy, run):
        # An occupied reservation is temporary. Only actual usage and
        # permanent lack of room for the next forecast require a decision.
        amount = forecast(policy, run, run.runtime) if run else 0
        insufficient = None
        for name, item in self.balances(policy, run):
            reason = "tokens" if name == "run" else name + "_tokens"
            if item.exhausted:
                stop = policy.on_exhaustion == "stop" or (run and run.on_exhaustion == "stop")
                return ("stopped" if stop else "paused", reason)
            if item.limit - item.used < amount:
                insufficient = ("paused", reason + "_reservation")
        return insufficient


def request_stop(db, row, reason):
    if row.cancel_requested:
        return
    from .domain import audit

    row.cancel_requested = True
    audit(
        db,
        row.project_id,
        "budget.stop_requested",
        "runner",
        {"run_id": row.run_id, "reason": reason, "generation": row.generation},
        row.id,
    )


def interrupt_if_exhausted(db, row, run):
    if run and run.quota_pool_id and row.runtime not in ("checks", "sync") and not row.cancel_requested:
        from . import quota

        pool = quota.pool_for(db, run)
        state = quota.balance(db, pool)
        if (state["used"] or 0) + state["unconfirmed"] >= pool.token_limit:
            request_stop(db, row, "pool_tokens")
            return
    limit = (row.agent_profile or {}).get("token_limit")
    if limit and not row.cancel_requested:
        used = db.scalar(
            select(func.sum(Usage.input_tokens + Usage.output_tokens)).where(
                Usage.attempt_id == row.id,
                Usage.project_id == row.project_id,
                Usage.final_evaluation.is_(False),
            )
        )
        if used is not None and used >= limit:
            request_stop(db, row, "agent_tokens")
            return
    policy = allocation(db, row.project_id)
    if policy.on_exhaustion != "stop" and (not run or run.on_exhaustion != "stop"):
        return
    decision = Budgets(db).decision(policy, run)
    if decision and decision[0] == "stopped":
        request_stop(db, row, decision[1])
