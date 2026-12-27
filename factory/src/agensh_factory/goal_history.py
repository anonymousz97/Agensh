"""Read a bounded cohort of agent goals without loading transcripts, prompts or test logs."""

from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import and_, func, or_, select

from .models import Attempt, Event, Run, RunCommand, Task, Usage, WorkPlan
from .optimization import WARNINGS
from .repairs import AGENTS
from .usage_queries import READ_MEASURED, TEAM, TOKENS, summed

MAX_GOALS = 200
ASKED = {"task.question", "plan.question", "repair.question"}
ANSWERED = {"task.answered", "plan.answered", "repair.answered"}
RETRIED = {"attempt.retried", "review.reassigned"}
CLOSED = {"task.question_closed", "repair.closed"}
WATCH = {"acp.optimization.warning", "codex.optimization.warning"}
KINDS = (
    ASKED
    | ANSWERED
    | RETRIED
    | CLOSED
    | WATCH
    | {
        "attempt.requeued",
        "attempt.waiting",
        "attempt.recovered",
        "plan.format_retry",
        "optimization.repeated_failure",
        "optimization.baseline",
    }
)


@dataclass
class Cost:
    tokens: int = 0
    cached: int = 0
    measured: int = 0
    cache_reads: int = 0
    partial: bool = False

    def include(self, other):
        self.tokens += other.tokens
        self.cached += other.cached
        self.measured += other.measured
        self.cache_reads += other.cache_reads
        self.partial |= other.partial

    def public(self):
        return dict(
            tokens=self.tokens if self.measured else None,
            cached=self.cached if self.cache_reads else None,
            partial=self.partial,
            partial_cache=self.cache_reads < self.measured,
        )


@dataclass
class Step:
    records: list = field(default_factory=list)
    cost: Cost = field(default_factory=Cost)

    @property
    def last(self):
        return self.records[-1]

    @property
    def status(self):
        row = self.last
        if row.status == "accepted" and (row.accepted_attempt_id != row.id or row.task_status != "done"):
            return "unverified"
        if row.status == "staged" and (row.staged_attempt_id != row.id or row.task_status != "staged"):
            return "unverified"
        if row.status in ("review", "accepting") and row.task_status != "review":
            return "unverified"
        if row.status == "tested" and row.handoff_failed:
            # The author is green but verification.automatic could not queue the Tester.
            return "unverified"
        return row.status


@dataclass
class Goal:
    id: str
    plan: object | None = None
    steps: dict = field(default_factory=dict)
    flags: dict = field(default_factory=lambda: defaultdict(set))
    resumes: int = 0
    renewals: int = 0

    @property
    def work(self):
        return [s for s in self.steps.values() if s.last.plan_step != 0]


def cohort(db, project_id, run_id, limit):
    key = func.coalesce(Task.plan_id, Task.id)
    same_plan = and_(
        WorkPlan.id == Task.plan_id,
        WorkPlan.run_id == Attempt.run_id,
        WorkPlan.project_id == Attempt.project_id,
    )
    scope = [
        Attempt.project_id == project_id,
        Task.project_id == project_id,
        or_(Attempt.run_id.is_(None), Run.id.is_not(None)),
        or_(Task.plan_id.is_(None), WorkPlan.id.is_not(None)),
    ]
    if run_id:
        scope.append(Attempt.run_id == run_id)

    def query(*fields):
        return (
            select(*fields)
            .select_from(Attempt)
            .join(Task, Task.id == Attempt.task_id)
            .outerjoin(WorkPlan, same_plan)
            .outerjoin(Run, and_(Run.id == Attempt.run_id, Run.project_id == project_id))
            .where(*scope)
        )

    # A plan competes for one position, regardless of how many branches it has.
    ranked = (
        query(key)
        .where(Attempt.runtime.in_(AGENTS))
        .group_by(key)
        .order_by(func.max(Attempt.created_at).desc(), key.desc())
        .limit(limit + 1)
    )
    # Seek on the project/time index before joining the whole history. Keep
    # ties and fall back to full ranking if repeated attempts fill the window.
    recent = select(Attempt.created_at).where(Attempt.project_id == project_id)
    if run_id:
        recent = recent.where(Attempt.run_id == run_id)
    cutoff = db.scalar(
        recent.order_by(Attempt.created_at.desc(), Attempt.id.desc()).offset(4 * limit).limit(1)
    )
    ids = db.scalars(ranked.where(Attempt.created_at >= cutoff)).all() if cutoff is not None else []
    if len(ids) <= limit:
        ids = db.scalars(ranked).all()
    truncated = len(ids) > limit
    goals = {k: Goal(k) for k in ids[:limit]}
    if not goals:
        return goals, truncated
    # Only selection is time bounded. Count older attempts too. Separate the
    # two disjoint task sets so each lookup can use its own index.
    targets = (
        select(Task.id)
        .where(Task.plan_id.in_(goals.keys()))
        .union_all(select(Task.id).where(Task.id.in_(goals.keys()), Task.plan_id.is_(None)))
        .subquery()
    )
    scope.extend(
        [
            Attempt.task_id == targets.c.id,
            or_(Attempt.runtime.in_(AGENTS), and_(Attempt.runtime == "checks", Task.plan_id.is_not(None))),
        ]
    )
    rows = query(
        key.label("goal_id"),
        Task.id.label("task_id"),
        Task.title,
        Task.plan_id,
        Task.plan_step,
        Task.status.label("task_status"),
        Task.accepted_attempt_id,
        Task.staged_attempt_id,
        Attempt.id,
        Attempt.run_id,
        Attempt.status,
        Attempt.runtime,
        Attempt.agent_role,
        Attempt.created_at,
        Attempt.started_at,
        Attempt.received_at,
        Attempt.error.is_not(None).label("handoff_failed"),
        Attempt.telemetry_error.is_not(None).label("usage_error"),
        Attempt.agent_profile["model"].as_string().label("model"),
        Attempt.repair.is_not(None).label("repair"),
        Attempt.repair["continued"].as_boolean().label("guided_repair"),
        Attempt.flow["kind"].as_string().label("flow"),
        Attempt.flow["continued"].as_boolean().label("guided_flow"),
        Attempt.recovery.is_not(None).label("recovered"),
        Attempt.independent_qa,
        Run.workflow,
        Run.renewed_at,
        Run.state.label("run_state"),
    ).order_by(Attempt.created_at, Attempt.id)
    owners = {}
    plans = set()
    for row in db.execute(rows):
        goal = goals[row.goal_id]
        step = goal.steps.setdefault(row.task_id, Step())
        step.records.append(row)
        owners[row.id] = (goal, step, row)
        if row.plan_id:
            plans.add(row.plan_id)
    if plans:
        attach_plans(db, project_id, goals, plans)
    if any(row.renewed_at is not None for _, _, row in owners.values()):
        # A renewal is an intervention only for work spanning that command.
        # Ignore other goals on the run, and renewals after the last attempt.
        windows = (
            query(
                key.label("goal_id"),
                Attempt.run_id,
                func.min(Attempt.created_at).label("first_at"),
                func.max(Attempt.created_at).label("last_at"),
            )
            .where(Run.renewed_at.is_not(None))
            .group_by(key, Attempt.run_id)
            .subquery()
        )
        crossed = (
            select(windows.c.goal_id, func.count())
            .join(RunCommand, RunCommand.run_id == windows.c.run_id)
            .where(
                RunCommand.action == "renew",
                RunCommand.state == "succeeded",
                RunCommand.created_at > windows.c.first_at,
                RunCommand.created_at <= windows.c.last_at,
            )
            .group_by(windows.c.goal_id)
        )
        for goal_id, count in db.execute(crossed):
            goals[goal_id].renewals = count
    assigned = query(Attempt.id, Attempt.run_id, Attempt.generation).subquery()
    attach_flags(db, project_id, owners, assigned)
    attach_costs(db, project_id, owners, assigned)
    return {k: v for k, v in goals.items() if v.steps}, truncated


def attach_plans(db, project_id, goals, ids):
    count = (
        select(Task.plan_id, func.count().label("steps"))
        .where(Task.project_id == project_id, Task.plan_id.in_(ids), Task.plan_step > 0)
        .group_by(Task.plan_id)
        .subquery()
    )
    for plan in db.execute(
        select(
            WorkPlan.id,
            func.substr(WorkPlan.goal, 1, 180).label("goal"),
            WorkPlan.state,
            WorkPlan.blocked_reason.is_not(None).label("blocked"),
            Run.workflow,
            count.c.steps,
        )
        .join(Run, and_(Run.id == WorkPlan.run_id, Run.project_id == project_id))
        .outerjoin(count, count.c.plan_id == WorkPlan.id)
        .where(WorkPlan.id.in_(ids), WorkPlan.project_id == project_id)
    ):
        goals[plan.id].plan = plan
    resumed = Event.detail["plan_id"].as_string()
    for key, n in db.execute(
        select(resumed, func.count())
        .where(Event.project_id == project_id, Event.kind == "plan.resumed", resumed.in_(ids))
        .group_by(resumed)
    ):
        goals[key].resumes = n


def attach_flags(db, project_id, owners, assigned):
    query = (
        select(Event.attempt_id, Event.kind, Event.detail["status"].as_string())
        .join(assigned, assigned.c.id == Event.attempt_id)
        .where(Event.project_id == project_id, Event.kind.in_(KINDS))
    )
    for aid, kind, status in db.execute(query):
        if aid not in owners:
            continue
        goal, _, _ = owners[aid]
        if kind in WATCH:
            if status in WARNINGS:
                goal.flags[aid].add(status)
        elif kind == "optimization.baseline":
            if status in ("failed", "cancelled"):
                goal.flags[aid].add("no_agent")
        else:
            goal.flags[aid].add(kind)


def attach_costs(db, project_id, owners, assigned):
    measured = set()
    ledger = (
        select(
            Usage.attempt_id,
            func.count().label("total"),
            summed(1).label("measured"),
            summed(TOKENS).label("tokens"),
            summed(1, READ_MEASURED).label("reads"),
            summed(Usage.cached_tokens, READ_MEASURED).label("cached"),
        )
        .join(
            assigned,
            and_(
                assigned.c.id == Usage.attempt_id,
                assigned.c.run_id.is_not_distinct_from(Usage.run_id),
                or_(Usage.generation.is_(None), Usage.generation == assigned.c.generation),
            ),
        )
        .where(Usage.project_id == project_id, TEAM)
        .group_by(Usage.attempt_id)
    )
    # Bound parameters on large plans. The scoped join always checks the run
    # and generation, even when looking up a small cohort by attempt ID.
    if len(owners) <= 500:
        ledger = ledger.where(Usage.attempt_id.in_(owners.keys()))
    for row in db.execute(ledger):
        if row.attempt_id not in owners:
            continue
        _, step, _ = owners[row.attempt_id]
        step.cost.include(
            Cost(
                tokens=int(row.tokens),
                cached=int(row.cached),
                measured=int(row.measured),
                cache_reads=int(row.reads),
                partial=row.measured != row.total,
            )
        )
        measured.add(row.attempt_id)
    for aid, (goal, step, row) in owners.items():
        if row.runtime not in AGENTS or row.started_at is None:
            continue
        if "attempt.requeued" in goal.flags[aid] or "no_agent" in goal.flags[aid]:
            continue
        if aid not in measured or row.usage_error or row.status in ("running", "unknown"):
            step.cost.partial = True
