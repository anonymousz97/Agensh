"""Local pre-dispatch observations. Never run, alter, or return the command argv."""

import time
from itertools import zip_longest

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from . import check_quality
from .check_path_tree import observe_paths
from .domain import Rejected, get_project, get_task
from .git_read import SHA, read
from .gitops import mirror_path, resolve, safe_check
from .models import Attempt, Run
from .runs import scoped_run
from .source_comparison import compare


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal: str = Field(default="", max_length=6000)
    run_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    checks: list[list[str]] | None = Field(default=None, max_length=20)

    @field_validator("checks")
    @classmethod
    def valid(cls, value):
        return [safe_check(command) for command in value] if value else value


def confirm_base(settings, project, expected):
    # The preview is a precondition, never a revision supplied to Git.
    current = resolve(mirror_path(settings, project), "refs/heads/" + project.base_branch)
    if current != expected:
        raise Rejected("The previewed base changed. Refresh the project and review the new revision")
    return current


def current_sync(db, project_id):
    row = db.scalar(
        select(Attempt)
        .where(
            Attempt.project_id == project_id,
            Attempt.runtime == "sync",
            Attempt.status.in_(("queued", "running", "unknown", "review", "accepting")),
        )
        .order_by(Attempt.created_at.desc(), Attempt.id.desc())
        .limit(1)
    )
    if row:
        return dict(id=row.id, status=row.status, base_sha=row.base_sha, source_sha=row.source_sha)


def git_status(settings, project):
    graph = compare(settings, project, dates=True)
    warnings = []
    local = "://" not in project.repository
    source = graph["mirror_source"]["state"]
    upstream = graph["mirror_upstream"]["state"]
    if not local:
        warnings.append("registered_remote")
    elif source == "behind":
        warnings.append("source_newer")
    elif source in ("diverged", "unrelated", "unknown"):
        warnings.append("source_" + source)
    if graph["upstream_ref"]:
        if upstream == "behind":
            warnings.append("upstream_newer")
        elif upstream in ("diverged", "unrelated", "unknown"):
            warnings.append("upstream_" + upstream)
    if not graph["mirror_sha"]:
        warnings.append("mirror_unknown")
    return dict(**graph, local=local, warnings=warnings)


def mirror_base_sha(mirror, base_branch):
    ref = f"refs/heads/{base_branch}"
    try:
        data = read(
            mirror,
            "--git-dir=.",
            "for-each-ref",
            "--count=1",
            "--format=%(refname)%09%(objectname)",
            "--",
            ref,
            limit=1024,
            timeout=2,
            env={"GIT_ALLOW_PROTOCOL": ""},
        )
    except (ValueError, OSError):
        return None
    name, _, raw_sha = data.removesuffix(b"\n").partition(b"\t")
    sha = raw_sha.decode("ascii", errors="replace")
    if name == ref.encode() and SHA.fullmatch(sha):
        return sha
    return None


def check_paths(mirror, sha, commands):
    candidates = []
    for position, command in commands:
        paths, unverified = check_quality.explicit_paths(command)
        if paths:
            candidates.append((position, paths, unverified))

    observed = observe_paths(mirror, sha, (path for _, paths, _ in candidates for path in paths))
    rows = []
    for position, paths, unverified in candidates:
        counts = dict(position=position, present=0, missing=0, unverified=unverified)
        for path in paths:
            counts[observed[path]] += 1
        rows.append(counts)
    return rows


def difference(db, project, run):
    # Runs are immutable. Show whether the selected run still matches project defaults,
    # or how the next run would differ from the most recently created one.
    other = (
        project
        if run
        else db.scalar(
            select(Run)
            .where(Run.project_id == project.id)
            .order_by(Run.created_at.desc(), Run.id.desc())
            .limit(1)
        )
    )
    if not other:
        return None
    selected = run or project
    positions = [
        n for n, (left, right) in enumerate(zip_longest(selected.checks, other.checks), 1) if left != right
    ]
    return dict(
        run_id=None if run else other.id,
        run_name=None if run else other.name,
        checks_changed=bool(positions),
        positions=positions,
        other_kinds=check_quality.analyze(other.checks)["kinds"],
        setup_changed=(other.setup or []) != (selected.setup or []),
    )


def changed_files(settings, project, row):
    """Measure the entire reviewed change, including merged siblings, at immutable commits."""
    if not (SHA.fullmatch(row.base_sha or "") and SHA.fullmatch(row.head_sha or "")):
        return None
    try:
        data = read(
            mirror_path(settings, project),
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--name-only",
            "-z",
            row.base_sha,
            row.head_sha,
            "--",
            limit=1024 * 1024,
            env={"GIT_ALLOW_PROTOCOL": ""},
        )
    except (ValueError, OSError):
        return None
    paths = [part.decode("utf-8", "replace") for part in data.split(b"\0") if part]
    return paths if len(paths) <= 5000 else None


def register_readiness(app, DB, USER, settings):
    url = "/api/projects/{project_id}/readiness"

    @app.get(url, tags=["projects"])
    def project_readiness(
        project_id: str,
        run_id: str | None = None,
        task_id: str | None = None,
        attempt_id: str | None = None,
        db=DB,
        user=USER,
    ):
        project = get_project(db, project_id)
        if attempt_id:
            row = db.get(Attempt, attempt_id)
            if (
                not row
                or row.project_id != project_id
                or (run_id and row.run_id != run_id)
                or (task_id and row.task_id != task_id)
            ):
                raise Rejected("Attempt not found in this scope")
            run_id = row.run_id
        run = scoped_run(db, project_id, run_id) if run_id else None
        checks = (run or project).checks
        paths = []
        mode = "policy"
        if attempt_id:
            mode = "changes"
            paths = changed_files(settings, project, row)
            # An old standalone attempt can predate a project policy change.
            checks = [item["command"] for item in row.checks if item.get("command")] or checks
        elif task_id:
            task = get_task(db, project_id, task_id)
            paths = check_quality.mentioned(task.title, task.description, task.criteria)
            mode = "task"
        graph = git_status(settings, project)
        graph["pending_sync"] = current_sync(db, project_id)
        if graph["pending_sync"]:
            graph["warnings"].append("sync_pending")
        sha = graph["mirror_sha"]
        commands = enumerate(checks, 1)
        if attempt_id:
            sha = row.head_sha
            # Scope advice retains its existing policy fallback. Tree observations require evidence
            # for this head, and positions refer to the original check records.
            commands = (
                (position, item["command"])
                for position, item in enumerate(row.checks, 1)
                if sha and item.get("head_sha") == sha and item.get("command")
            )
        return dict(
            observed_at=time.time(),
            git=graph,
            checks=check_quality.assess(checks, paths or ()),
            check_paths=check_paths(mirror_path(settings, project), sha, commands),
            run_id=run_id,
            mode=mode,
            scope_available=paths is not None,
            compared=None if attempt_id else difference(db, project, run),
        )

    @app.post(url + "/preview", tags=["projects"])
    def preview_readiness(project_id: str, payload: Preview, db=DB, user=USER):
        project = get_project(db, project_id)
        if payload.checks is not None and db.info["role"] != "owner":
            raise HTTPException(403, "Only owners may preview a draft acceptance policy")
        if payload.checks is not None and payload.run_id:
            raise Rejected("A run uses the policy saved at creation")
        policy = scoped_run(db, project_id, payload.run_id) if payload.run_id else project
        checks = policy.checks if payload.checks is None else payload.checks
        mirror = mirror_path(settings, project)
        return dict(
            checks=check_quality.assess(checks, check_quality.mentioned(payload.goal)),
            check_paths=check_paths(
                mirror, mirror_base_sha(mirror, project.base_branch), enumerate(checks, 1)
            ),
        )
