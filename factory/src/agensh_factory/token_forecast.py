"""Project-local reference costs. No prompts, model calls or changes to admission."""

from dataclasses import dataclass
from math import ceil
from statistics import median

from .autonomy import FINAL, outcome
from .domain import Rejected
from .goal_history import MAX_GOALS, cohort
from .plans import scoped_plan
from .runs import scoped_run, used_tokens
from .usage_queries import plan_totals


@dataclass(frozen=True)
class Sample:
    tokens: int
    provider: str
    workflow: str
    model: str | None


def sample(step):
    # Include failed turns, Tester and repairs, not just the successful final turn.
    if step.cost.partial or not step.cost.measured:
        return None
    agents = [a for a in step.records if a.runtime not in ("sync", "checks")]
    if not agents:
        return None
    providers = {"antigravity" if a.runtime == "antigravity" else "codex" for a in agents}
    if len(providers) != 1:
        return None
    primary = next((a for a in agents if a.flow != "qa"), agents[0])
    workflow = primary.workflow or ("verified" if primary.independent_qa else "manual")
    return Sample(step.cost.tokens, providers.pop(), workflow, primary.model)


def observations(history):
    plans, planners, steps = [], [], []
    for goal in history.values():
        total = 0
        planner = None
        complete = True
        for step in goal.steps.values():
            value = sample(step)
            planning = step.last.plan_step == 0
            if value is None or step.status not in (
                ("planned",) if planning else ("review", "accepted", "staged")
            ):
                complete = False
                continue
            if planning:
                planner = value
                planners.append(value)
            else:
                steps.append(value)
            total += value.tokens
        if planner and complete and outcome(goal) in FINAL:
            plans.append(Sample(total, planner.provider, planner.workflow, planner.model))
    return plans, planners, steps


def distribution(values, run):
    provider = "antigravity" if run.runtime == "antigravity" else "codex"
    available = [item for item in values if item.provider == provider]
    same = [item for item in available if item.workflow == run.workflow]
    exact = [item for item in same if run.model and item.model == run.model]
    for match, candidates in [("model", exact), ("workflow", same), ("provider", available)]:
        if candidates:
            data = sorted(item.tokens for item in candidates)
            n = len(data)
            return dict(
                samples=n,
                median=ceil(median(data)),
                p90=data[ceil(0.9 * n) - 1] if n >= 5 else None,
                match=match,
            )
    return dict(samples=0, median=None, p90=None, match=None)


def estimate(db, project_id, run_id, *, steps=None, plan_id=None):
    run = scoped_run(db, project_id, run_id)
    if run.runtime == "checks":
        raise Rejected("Checks-only runs have no agent cost")
    plan = scoped_plan(db, project_id, plan_id) if plan_id else None
    if plan and plan.run_id != run.id:
        raise Rejected("The plan belongs to another run")
    history, truncated = cohort(db, project_id, None, MAX_GOALS)
    if plan:
        history.pop(plan.id, None)
    goals, planner, step = [distribution(items, run) for items in observations(history)]
    spent = plan_totals(db, plan) if plan else None
    balance = max(0, run.token_limit - used_tokens(db, run.id)) if run.token_limit else None
    baseline = spent["tokens"] if spent and not spent["partial"] else (None if spent else planner["median"])
    source = step if steps is not None else goals
    multiplier = steps or 1
    expected = source["median"] * multiplier if source["median"] is not None else None
    upper = source["p90"] * multiplier if source["p90"] is not None else None
    total = (
        expected
        if steps is None
        else (expected + baseline if expected is not None and baseline is not None else None)
    )
    remaining = expected if plan and steps is not None else total
    return dict(
        history_window=MAX_GOALS,
        truncated=truncated,
        goals=goals,
        planner=planner,
        step=step,
        basis=("steps" if steps else "goals") if expected is not None else "insufficient",
        steps=steps,
        expected=expected,
        upper=upper,
        expected_total=total,
        spent=spent["tokens"] if spent else None,
        partial=bool(spent and spent["partial"]),
        budget_left=balance,
        over_budget=balance is not None and remaining is not None and remaining > balance,
    )
