"""Trusted local dependency setup and conservative project timing suggestions."""

import math
import re

from sqlalchemy import select

from .gitops import git, mirror_path, resolve, safe_check
from .models import Attempt


def timings(db, project_id):
    recent = db.execute(
        select(Attempt.started_at, Attempt.ended_at)
        .where(
            Attempt.project_id == project_id,
            Attempt.status.in_(("tested", "staged", "review", "accepted", "rejected", "planned")),
            Attempt.started_at.is_not(None),
            Attempt.ended_at > Attempt.started_at,
        )
        .order_by(Attempt.ended_at.desc(), Attempt.id.desc())
        .limit(30)
    )
    spans = [end - start for start, end in recent if math.isfinite(end - start)]
    # Successful elapsed time includes setup, the agent and acceptance. Leave
    # slack for a cold cache. A run needs room for several turns and repairs.
    longest = max(spans, default=0)
    timeout = min(86400, max(1800, math.ceil((longest * 1.5 + 120) / 60) * 60))
    return dict(timeout=timeout, duration=duration(timeout), samples=len(spans))


def duration(timeout):
    return min(604800, max(21600, timeout * 8))


def suggestions(settings, project):
    """Suggest argv only for known lockfiles in roots named by trusted checks."""
    roots = [""]
    for command in project.checks:
        for flag in ("--project", "--prefix", "--dir", "-C"):
            if flag not in command:
                continue
            index = command.index(flag) + 1
            if index >= len(command):
                continue
            value = command[index].removeprefix("./").rstrip("/")
            if (
                value not in roots
                and len(value) <= 180
                and re.fullmatch(r"[A-Za-z0-9_][\w.-]*(?:/[A-Za-z0-9_][\w.-]*)*", value)
            ):
                roots.append(value)
    candidates = {}
    for root in roots[:16]:
        prefix = root + "/" if root else ""
        candidates[prefix + "package-lock.json"] = [
            "npm",
            "ci",
            "--ignore-scripts",
            "--no-fund",
            "--no-audit",
            *(["--prefix", root] if root else []),
        ]
        candidates[prefix + "uv.lock"] = ["uv", "sync", "--frozen", *(["--project", root] if root else [])]
    paths = git(
        mirror_path(settings, project),
        "ls-tree",
        "--name-only",
        "-r",
        "refs/heads/" + project.base_branch,
        "--",
        *candidates,
    ).splitlines()
    return [command for path, command in candidates.items() if path in paths][:12]


def prepare(runner, run, row, project, path, *, baseline=False):
    # Gitea checks are executed inside isolated CI. Never run their commands,
    # or project setup, on the worker host. Planners need only source access.
    if (run and run.delivery != "local") or (row.agent_profile or {}).get("planning"):
        return
    commands = run.setup if run else project.setup
    if not commands:
        return
    start = resolve(path, "HEAD")
    branch = git(path, "rev-parse", "--abbrev-ref", "HEAD")
    for index, command in enumerate(commands):
        phase = ("baseline-" if baseline else "") + f"setup-{index}"
        code, _ = runner.process(row.id, safe_check(command), path, phase, row.generation)
        if code:
            raise ValueError(f"Setup {index + 1} failed (exit {code}). Inspect private {phase}.log")
        if (
            resolve(path, "HEAD") != start
            or git(path, "rev-parse", "--abbrev-ref", "HEAD") != branch
            or git(path, "status", "--porcelain", "--untracked-files=all")
        ):
            raise ValueError(
                "Setup changed the revision or checkout. Only ignored dependency files are allowed"
            )
