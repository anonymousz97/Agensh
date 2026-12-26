"""Revision-pinned Gitea operations for a Factory-owned private repository."""

import time
from urllib.parse import quote

from .acp_runtime import load_core
from .domain import Rejected

BASE = "factory/current-base"
HEAD = "factory/acceptance"
REVIEW = "factory/review"
CONTEXTS = (BASE, HEAD, REVIEW)


def rules(settings):
    return load_core(settings.agensh_root, "factory_gates", "skills/library/revision_gate.py")


def protection(repo, branch):
    return repo.get("/branch_protections/" + quote(branch, safe=""), missing=True)


def verify_protection(repo, branch):
    current = protection(repo, branch) or {}
    required = (
        "dismiss_stale_approvals",
        "ignore_stale_approvals",
        "enable_status_check",
        "block_on_outdated_branch",
        "block_on_rejected_reviews",
    )
    if (
        not all(current.get(k) for k in required)
        or current.get("enable_push")
        or current.get("required_approvals") != 1
        or set(current.get("status_check_contexts") or []) != set(CONTEXTS)
    ):
        raise Rejected(
            "Gitea protection changed. Inspect required reviews, stale approvals and check contexts"
        )


def protect(repo, branch):
    if not repo.get("").get("allow_fast_forward_only_merge"):
        repo.request(
            "PATCH",
            "",
            data=dict(
                allow_fast_forward_only_merge=True,
                allow_merge_commits=False,
                allow_rebase=False,
                allow_rebase_explicit=False,
                allow_squash_merge=False,
                allow_manual_merge=False,
                default_merge_style="fast-forward-only",
            ),
        )
    if not protection(repo, branch):
        repo.request(
            "POST",
            "/branch_protections",
            data=dict(
                rule_name=branch,
                enable_push=False,
                enable_status_check=True,
                status_check_contexts=list(CONTEXTS),
                required_approvals=1,
                dismiss_stale_approvals=True,
                ignore_stale_approvals=True,
                block_on_outdated_branch=True,
                block_on_rejected_reviews=True,
            ),
        )
    verify_protection(repo, branch)


def invite(repo, username):
    repo.request("PUT", "/collaborators/" + quote(username, safe=""), data={"permission": "write"})


def open_pull(repo, base, branch, title, body):
    for pull in repo.get("/pulls", params={"state": "open", "limit": 50}):
        if (
            pull["head"]["ref"] == branch
            and pull["base"]["ref"] == base
            and pull["user"]["login"] == repo.owner["username"]
        ):
            return pull["number"]
    result = repo.request("POST", "/pulls", data=dict(base=base, head=branch, title=title, body=body))
    return result["number"]


def ready(repo, number, head, base):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        pull = repo.get(f"/pulls/{number}")
        if pull["state"] != "open" or pull["merged"] or pull["user"]["login"] != repo.owner["username"]:
            raise Rejected("Pull request is closed or was opened by another user")
        if pull["head"]["sha"] == head and pull["base"]["sha"] == base and pull.get("mergeable"):
            return pull
        time.sleep(0.3)
    raise Rejected("Pull request changed, conflicts or is still being indexed. Check both revisions")


def close_unmerged(repo, number, head, base, target, record):
    url = f"/pulls/{number}"
    if record["state"] == "open":
        repo.request("PATCH", url, data={"state": "closed"})
    closed = repo.get(url)
    if (
        closed.get("merged") is not False
        or closed["state"] != "closed"
        or closed["head"]["sha"] != head
        or repo.head(target) != base
    ):
        raise Rejected("Cannot confirm an unmerged close. Keep the project locked for reconciliation")


def approve(peer, number, head, body):
    return peer.request(
        "POST", f"/pulls/{number}/reviews", data={"event": "APPROVED", "commit_id": head, "body": body}
    )


def approval(settings, repo, number, head, reviewer):
    rows = repo.get(f"/pulls/{number}/reviews", params={"limit": 50})
    if len(rows) >= 50:
        raise Rejected("Too many review decisions to establish the latest approval")
    found = rules(settings).approvals(rows, repo.owner["username"], head, {reviewer})
    return (found.get(reviewer) or {}).get("id")


def status(repo, sha, context, state):
    return repo.request(
        "POST",
        f"/statuses/{sha}",
        data={"state": state, "context": context, "description": "Factory revision check"},
    )


def statuses(repo, sha):
    combined = repo.get(f"/commits/{sha}/status")
    rows = combined.get("statuses") or []
    if combined.get("sha") != sha:
        return False
    for context in CONTEXTS:
        latest = max(
            (row for row in rows if row.get("context") == context),
            key=lambda row: row.get("id", 0),
            default={},
        )
        if (
            latest.get("status") != "success"
            or (latest.get("creator") or {}).get("login") != repo.owner["username"]
        ):
            return False
    return True


def verify_merge(settings, repo, number, head, base, source, target, reviewer, review_id):
    verify_protection(repo, target)
    pull = ready(repo, number, head, base)
    if (
        pull["head"]["ref"] != source
        or pull["base"]["ref"] != target
        or repo.head(source) != head
        or repo.head(target) != base
    ):
        raise Rejected("Pull refs no longer match the reviewed revisions")
    if not statuses(repo, head):
        raise Rejected("Gitea checks are missing, pending, failed or belong to another account")
    if not review_id or approval(settings, repo, number, head, reviewer) != review_id:
        raise Rejected("Current revision has no matching independent approval")


def merge(settings, repo, number, head, base, source, target, reviewer, review_id, *, before_send=None):
    verify_merge(settings, repo, number, head, base, source, target, reviewer, review_id)
    if before_send:
        before_send()
    repo.request(
        "POST",
        f"/pulls/{number}/merge",
        data={
            "Do": "fast-forward-only",
            "head_commit_id": head,
            "force_merge": False,
            "merge_when_checks_succeed": False,
            "delete_branch_after_merge": False,
        },
    )
