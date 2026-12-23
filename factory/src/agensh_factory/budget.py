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
            if item.limit < amount:
                raise Rejected(f"Reservation exceeds {name} token limit")
