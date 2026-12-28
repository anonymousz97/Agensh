"""Resolve role settings once, at the durable task assignment boundary."""

import hashlib
import json
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select

from .domain import Rejected
from .models import PR_DELIVERIES, AgentPolicy, public_profile

Role = Literal[
    "main", "helper", "planner", "architect", "developer", "junior", "reviewer", "tester", "documentation"
]
Kind = Literal["general", "feature", "bugfix", "refactor", "design", "review", "test", "docs", "research"]
Complexity = Literal["simple", "normal", "complex"]
Skill = Literal["plan", "review", "test", "document", "performance"]
Runtime = Literal["checks", "codex", "agensh", "auto", "antigravity"]
ModelId = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=120, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/-]*$")
]
Effort = Annotated[str, StringConstraints(max_length=32, pattern=r"^[a-z][a-z0-9_-]*$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Selection(Strict):
    model: ModelId | None = None
    effort: Effort | None = None


class TaskAgent(Selection):
    role: Role | None = None
    kind: Kind = "general"
    complexity: Complexity = "normal"


class Profile(Selection):
    runtime: Literal["codex", "agensh"] | None = None
    timeout: int | None = Field(None, ge=1, le=86400)
    max_concurrency: int | None = Field(None, ge=0, le=32)
    token_limit: int | None = Field(None, ge=0, le=2_000_000_000)
    fallback_model: ModelId | Literal[""] | None = None
    permissions: Literal["read-only", "workspace-write"] | None = None
    targeted_reads: bool | None = None
    compact_tools: bool | None = None
    tool_output_token_limit: int | None = Field(None, ge=0, le=100_000)
    baseline_checks: bool | None = None
    detect_repeated_actions: bool | None = None
    no_progress_warning: bool | None = None
    instructions: str | None = Field(None, max_length=4000, pattern=r"^[^\x00]*$")
    skills: list[Skill] | None = Field(None, max_length=len(get_args(Skill)))

    @model_validator(mode="after")
    def validate_values(self):
        if self.tool_output_token_limit and self.tool_output_token_limit < 512:
            raise ValueError("Use 0 to remove the override or at least 512 tokens per tool result")
        if self.model and self.model == self.fallback_model:
            raise ValueError("Choose a different fallback model")
        if self.skills and len(self.skills) != len(set(self.skills)):
            raise ValueError("Duplicate skills")
        return self


class Rule(Strict):
    kind: Kind | None = None
    complexity: Complexity | None = None
    role: Role

    @model_validator(mode="after")
    def condition(self):
        if not (self.kind or self.complexity):
            raise ValueError("Specify a task kind or complexity")
        return self


class PolicyInput(Strict):
    version: int = Field(ge=0)
    profiles: dict[Role | Literal["default"], Profile] = Field(default_factory=dict)
    rules: list[Rule] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def distinct_conditions(self):
        if len({(r.kind, r.complexity) for r in self.rules}) != len(self.rules):
            raise ValueError("Duplicate routing condition")
        return self


class GlobalPolicyInput(PolicyInput):
    disabled_models: list[ModelId] = Field(default_factory=list, max_length=100)


def policy(db, scope):
    row = db.scalar(
        select(AgentPolicy).where(AgentPolicy.scope == scope).order_by(AgentPolicy.version.desc()).limit(1)
    )
    return row or AgentPolicy(scope=scope, version=0, profiles={}, rules=[], disabled_models=[])


def choose_role(selection, project, factory):
    if selection.get("role"):
        return selection["role"], "task"
    for scope, layer in (("project", project), ("global", factory)):
        for rule in layer.rules:
            if all(rule.get(k, selection[k]) == selection[k] for k in ("kind", "complexity")):
                return rule["role"], scope + ".rules"
    return "main", "default"


def routing_context(db, project_id):
    from .model_registry import observation

    return policy(db, "global"), policy(db, project_id), observation(db)


def preview(context, selection, run, *, admin=False):
    role, spec = resolve_agent(context, selection, run, run.runtime if run else "codex")
    return {"agent_role": role, "agent_profile": public_profile(spec, admin=admin)}


def resolve_agent(context, task_agent, run, runtime, *, planning=False, verifying=False):
    if runtime in ("checks", "sync"):
        return None, None
    if not run and runtime != "codex":
        raise Rejected("Role-based runtime selection requires a Project Run")
    factory, project, catalog = context
    selection = {"kind": "general", "complexity": "normal", **(task_agent or {})}
    role, source = choose_role(selection, project, factory)
    spec = dict(
        provider="codex",
        role_source=source,
        requested_runtime=runtime,
        versions={"global": factory.version, "project": project.version},
        runtime="agensh",
        model=None,
        model_source="worker",
        effort=None,
        effort_source="worker",
        permissions="workspace-write",
        token_limit=0,
        max_concurrency=0,
        targeted_reads=False,
        compact_tools=False,
        tool_output_token_limit=0,
        baseline_checks=False,
        detect_repeated_actions=True,
        no_progress_warning=False,
        skills=[],
        timeout=None,
        fallback_model=None,
    )
    for scope, layer in (("global", factory), ("project", project)):
        for key in ("default", role):
            values = layer.profiles.get(key, {})
            spec.update(values)
            for field in ("model", "effort"):
                if field in values:
                    spec[field + "_source"] = scope + "." + key
    for field in ("model", "effort"):
        if run and getattr(run, field):
            spec[field], spec[field + "_source"] = getattr(run, field), "run"
        if selection.get(field):
            spec[field], spec[field + "_source"] = selection[field], "task"
    if runtime != "auto":
        spec["runtime"] = runtime
    if planning:
        # Analysis ends without a revision or a PR. The configured role cannot grant writes.
        spec.update(permissions="read-only", baseline_checks=False, planning=True)
    if verifying:
        if role != "tester":
            raise Rejected("Only the tester can perform independent verification")
        spec.update(permissions="read-only", baseline_checks=False)
    if run:
        spec["timeout"] = min(run.timeout, spec["timeout"] or run.timeout)
        if (
            not (planning or verifying)
            and run.delivery in PR_DELIVERIES
            and spec["permissions"] == "read-only"
        ):
            raise Rejected("Read-only assignments cannot deliver a PR. Use a local run")
    if runtime == "antigravity":
        if selection.get("model") or selection.get("effort"):
            raise Rejected("Remove the task's Codex model and effort to use the Antigravity run model")
        if not run.model or not run.mgy_profile or run.model in factory.disabled_models:
            raise Rejected("Select an enabled Antigravity model and profile in a new run")
        # Model IDs encode the variant. Codex defaults and fallback never cross providers.
        spec.update(
            provider="antigravity",
            mgy_profile=run.mgy_profile,
            model=run.model,
            requested_model=run.model,
            model_source="run",
            effort=None,
            effort_source="run",
            fallback_model=None,
            compact_tools=False,
            tool_output_token_limit=0,
            detect_repeated_actions=False,
            no_progress_warning=False,
        )
    else:
        select_model(catalog, spec, factory.disabled_models, wait=getattr(run, "auto_recover", False))
    # Opt-in comparison protects a browser preview against concurrent edits and new fallback decisions.
    decision = (
        spec["versions"],
        role,
        spec["runtime"],
        spec["requested_model"],
        spec["model"],
        spec["effort"],
        spec.get("fallback_reason"),
    )
    if runtime == "antigravity":
        decision += (run.mgy_profile,)
    spec["revision"] = hashlib.sha256(json.dumps(decision, sort_keys=True).encode()).hexdigest()
    return role, spec


def requested_runtime(row):
    return (row.agent_profile or {}).get("requested_runtime", row.runtime)


def select_model(catalog, spec, disabled, *, wait=False):
    """Use positive worker evidence for fallback, never replay an interrupted turn."""
    models = {m["id"]: m for m in catalog["models"]}
    # Pin a known default too. A later catalog refresh must not change queued work.
    defaults = [m for m, entry in models.items() if entry["default"]]
    if not spec["model"] and len(defaults) == 1:
        spec["model"] = defaults[0]
    requested = spec["requested_model"] = spec["model"]
    reason = None
    if requested in disabled:
        reason = "disabled"
    elif models and requested and requested not in models:
        reason = "not_listed"
    if reason:
        fallback = spec.get("fallback_model")
        if fallback not in models or fallback in disabled:
            if reason == "not_listed" and wait:
                # An opted-in run can queue this exact model, including a
                # mandatory Tester whose author has already delivered a commit.
                spec["await_model"] = True
                return
            raise Rejected(
                "Requested model unavailable. Choose a model listed by the worker or a valid fallback"
            )
        spec.update(model=fallback, fallback_reason=reason)
    elif not requested and disabled:
        raise Rejected("Cannot verify the worker default. Select an enabled model explicitly")
    check_effort(models.get(spec["model"]), spec["effort"])


def check_effort(model, effort):
    if model and effort and effort not in model["efforts"]:
        raise Rejected("Reasoning effort is not supported by the selected model")
