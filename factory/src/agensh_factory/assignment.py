"""The dispatch envelope has one canonical identity across the lease, receiver and receipts."""

import re

from .acp_runtime import COMPACT_FEATURES, load_core


def identity(attempt):
    return {
        "attempt_id": attempt.id,
        "command_id": attempt.id,
        "project_id": attempt.project_id,
        "task_id": attempt.task_id,
        "request_version": attempt.request_version,
        "slot": attempt.slot,
        "generation": attempt.generation,
        "run_id": attempt.run_id,
    }


def validate(fields):
    if not isinstance(fields, dict):
        raise ValueError("Expected an assignment object")
    for key in ("project_id", "run_id", "task_id", "attempt_id", "command_id", "generation"):
        if key == "run_id" and fields.get(key) is None:
            continue
        if not isinstance(fields.get(key), str) or not re.fullmatch(r"[a-f0-9]{32}", fields[key]):
            raise ValueError(f"Invalid assignment {key}")
    for key in ("slot", "request_version"):
        if type(fields.get(key)) is not int or fields[key] < 1:
            raise ValueError(f"Invalid assignment {key}")
    if fields["command_id"] != fields["attempt_id"]:
        raise ValueError("Invalid command identity")


def instructions(
    settings, attempt, task, *, checkout=None, base=None, brief=None, review_context=None, lessons=()
):
    fields = identity(attempt)
    validate(fields)
    policy = load_core(settings.agensh_root, "factory_assignment", "tasks/software_factory/assignment.py")
    prompt = policy.render_assignment(fields, task.title, task.description, task.criteria)
    if getattr(attempt, "agent_profile", None):
        prompt += "\n" + policy.render_profile(attempt.agent_role, attempt.agent_profile)
    if getattr(task, "plan_id", None) or getattr(attempt, "agent_profile", None):
        dialogue = getattr(task, "plan_dialogue", None) or []
        if (repair := getattr(attempt, "repair", None)) and repair["continued"]:
            # The pinned continuation supplies this decision with its check evidence.
            dialogue = [entry for entry in dialogue if entry["attempt_id"] != repair["source_id"]]
        prompt += policy.render_plan_turn(getattr(task, "plan_step", None), dialogue, brief)
        if (getattr(attempt, "idempotency_key", None) or "").startswith("format:"):
            prompt += policy.FORMAT_RETRY
    if lessons:
        prompt += policy.render_lessons(lessons)
    if review_context:
        prompt += policy.render_review_context(review_context)
    if flow := getattr(attempt, "flow", None):
        prompt += policy.render_continuation(flow, provider=attempt.agent_profile.get("provider"))
    if checkout and base and (getattr(attempt, "agent_profile", None) or {}).get("targeted_reads"):
        from .source_hints import hints

        prompt += policy.render_hints(*hints(checkout, base, task))
    return prompt


def options(row, run):
    """Old queued attempts predate the profile snapshot and use their run settings."""
    profile = row.agent_profile or {}
    return {
        "model": profile.get("model", run.model if run else None),
        "effort": profile.get("effort", run.effort if run else None),
        "permissions": profile.get("permissions", "workspace-write"),
        "timeout": profile.get("timeout") or (run.timeout if run else None),
        "compact_tools": profile.get("compact_tools", False),
        "tool_output_token_limit": profile.get("tool_output_token_limit", 0),
        "detect_repeated_actions": profile.get("detect_repeated_actions", False),
        "no_progress_warning": profile.get("no_progress_warning", False),
    }


def direct_command(settings, run, row, prompt):
    config = options(row, run)
    args = [
        settings.codex_binary,
        "exec",
        "--json",
        "--sandbox",
        config["permissions"],
        "--no-subagents",
        "--ignore-user-config",
        "--ephemeral",
    ]
    for key in ("model", "effort"):
        if config[key]:
            args.extend(["--" + key, config[key]])
    if config["compact_tools"]:
        args.extend([*COMPACT_FEATURES, "--web-search", "disabled"])
    if limit := config["tool_output_token_limit"]:
        # A per-invocation integer, never arbitrary operator-supplied CLI overrides.
        args.extend(["-c", f"tool_output_token_limit={limit}"])
    return [*args, "--", prompt]


def verify_checkout(settings, attempt_id, path, expected_head):
    """Verify the exact starting ref in the assigned clone, including a repair or merged tip."""
    from .worktrees import observe

    current = observe(settings, attempt_id, str(path))
    if (
        current["state"] != "observed"
        or current["branch"] != "factory/" + attempt_id
        or current["sha"] != expected_head
    ):
        raise ValueError("Cannot verify the assigned checkout branch and revision. Agent was not started")


def verify_read_only(path, base):
    from .gitops import git, resolve

    if resolve(path, "HEAD") != base or git(path, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("A read-only assignment changed the checkout. Delivery refused")
