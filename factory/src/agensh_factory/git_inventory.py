"""Read a stable page of the private Git DAG. A moved ref invalidates old cursors."""

import hashlib
import json
import time

from fastapi import APIRouter, HTTPException, Query
from itsdangerous import BadData, URLSafeSerializer

from .checkout_api import attach_attempts, register_checkouts
from .domain import Rejected, get_project
from .git_read import branches, commits, diff, distances, worktrees
from .gitops import GitError, mirror_path
from .history import Cursor, Limit


def _offset(signer, cursor, snapshot):
    if cursor is None:
        return 0
    try:
        key, position = signer.loads(cursor)
        if type(position) is not int or position <= 0 or signer.dumps([key, position]) != cursor:
            raise ValueError
    except (BadData, TypeError, ValueError):
        raise HTTPException(422, "Invalid Git page cursor") from None
    if key != snapshot:
        raise Rejected("Mirror changed while paging. Restart from the first page")
    return position


def inventory(settings, project, limit, branch_cursor, commit_cursor, search):
    repo = mirror_path(settings, project)
    refs = branches(repo)
    base = refs.get(project.base_branch)
    if not base:
        raise GitError("Mirror base is unavailable")
    fingerprint = hashlib.sha256(json.dumps(refs, sort_keys=True).encode()).hexdigest()

    def signer(kind, query=None):
        return URLSafeSerializer(settings.signing_key, salt=json.dumps(["dag-v1", project.id, kind, query]))

    branch_signer, commit_signer = signer("branches", search), signer("commits")
    start = _offset(branch_signer, branch_cursor, fingerprint)
    offset = _offset(commit_signer, commit_cursor, fingerprint)
    names = [(name, sha) for name, sha in refs.items() if not search or search.casefold() in name.casefold()]
    page = tuple(names[start : start + limit])
    counts = distances(repo, base, page)
    roots = ("\n".join(sorted(set(refs.values()))) + "\n").encode()
    graph = commits(repo, roots, offset, limit)
    trees = worktrees(repo)
    return dict(
        source="factory-mirror",
        base_sha=base,
        observed_at=time.time(),
        snapshot=fingerprint,
        limit=limit,
        branch_count=len(refs),
        matching=len(names),
        branches=[
            dict(name=name, sha=sha, ahead=counts[sha][0], behind=counts[sha][1]) for name, sha in page
        ],
        commits=graph[:limit],
        mirror_worktrees=trees,
        worktrees="\n".join(t["kind"] for t in trees),
        next_branch_cursor=branch_signer.dumps([fingerprint, start + limit])
        if start + limit < len(names)
        else None,
        next_commit_cursor=commit_signer.dumps([fingerprint, offset + limit]) if len(graph) > limit else None,
    )


def register_git(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["git"])

    @router.get("/git")
    def git_inventory(
        project_id: str,
        limit: Limit = 40,
        branch_cursor: Cursor = None,
        commit_cursor: Cursor = None,
        search: str | None = Query(None, min_length=1, max_length=200),
        db=DB,
        user=USER,
    ):
        project = get_project(db, project_id)
        result = inventory(settings, project, limit, branch_cursor, commit_cursor, search)
        attach_attempts(db, project.id, result["branches"])
        return result

    @router.get("/diff")
    def git_diff(
        project_id: str,
        base: str = Query(min_length=1, max_length=1024),
        head: str = Query(min_length=1, max_length=1024),
        expected_base: str | None = Query(None, pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$"),
        expected_head: str | None = Query(None, pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$"),
        stat_only: bool = False,
        db=DB,
        user=USER,
    ):
        project = get_project(db, project_id)
        return diff(
            mirror_path(settings, project), base, head, expected_base, expected_head, stat_only=stat_only
        )

    register_checkouts(router, DB, USER, settings)
    app.include_router(router)
