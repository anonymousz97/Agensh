"""The dispatch envelope has one canonical identity across the lease, receiver and receipts."""

import re

from .acp_runtime import load_core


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


def instructions(settings, attempt, task):
    fields = identity(attempt)
    validate(fields)
    policy = load_core(settings.agensh_root, "factory_assignment", "tasks/software_factory/assignment.py")
    return policy.render_assignment(fields, task.title, task.description, task.criteria)
