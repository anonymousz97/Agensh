"""GitHub PR identity and side effects. The caller journals each write before sending it."""

from .domain import Rejected
from .github_evidence import collection
from .github_forge import SHA, number


def marker(row):
    return f"<!-- factory:{row.run_id}:{row.id}:{row.head_sha} -->"


def create(repo, project, run, row, ticket):
    qa = (row.flow or {}).get("verdict") == "pass"
    body = "\n".join(
        [
            marker(row),
            f"Task `{row.task_id}` · Attempt `{row.id}`",
            f"Verified head `{row.head_sha}` on base `{row.base_sha}`",
            f"Offline checks passed on base and head ({len(run.checks)} each).",
            "Independent Tester passed." if qa else "No independent Tester required by this workflow.",
            f"Protected paths acknowledged: {len(ticket.protected_paths)}.",
        ]
    )
    response = repo.request(
        "POST",
        "/pulls",
        body=dict(
            head=row.branch,
            base=project.base_branch,
            title=f"Factory task {row.task_id}",
            body=body,
            draft=run.github_config["draft_pr"],
        ),
    )
    if not number(response.get("number")):
        raise Rejected("GitHub did not confirm the PR number")
    return response["number"]


def find(repo, row):
    """A lost create acknowledgement may already refer to a closed or merged PR."""
    owner = repo.name.split("/")[0]
    items = collection(repo, "/pulls", params={"state": "all", "head": f"{owner}:{row.branch}"})
    if (
        len(items) != 1
        or marker(row) not in (items[0].get("body") or "")
        or not number(items[0].get("number"))
    ):
        raise Rejected("GitHub PR creation unconfirmed. Verify the attempt branch and PR before continuing")
    return items[0]["number"]


def inspect(repo, project, row, ticket, pull):
    if not number(pull):
        raise Rejected("Invalid GitHub pull number")
    record = repo.get(f"/pulls/{pull}")
    head, base = record.get("head") or {}, record.get("base") or {}
    identity = repo.identity
    if (
        record.get("number") != pull
        or not number(record.get("id"))
        or ticket.external.get("pull_id", record["id"]) != record["id"]
        or (record.get("user") or {}).get("id") != identity["user_id"]
        or head.get("ref") != row.branch
        or head.get("sha") != row.head_sha
        or base.get("ref") != project.base_branch
        or (record.get("state") == "open" and base.get("sha") != row.base_sha)
        or any((side.get("repo") or {}).get("id") != identity["repository_id"] for side in (head, base))
        or (not ticket.pull and marker(row) not in (record.get("body") or ""))
        or type(record.get("merged")) is not bool
        or record.get("state") not in ("open", "closed")
        or (record["merged"] and record["state"] != "closed")
    ):
        raise Rejected("GitHub PR identity, branch or reviewed SHA changed. Reconcile manually")
    merged = record["merged"]
    sha = record.get("merge_commit_sha") if merged else None
    if merged and (
        not SHA.fullmatch(sha or "") or not record.get("merged_at") or record.get("draft") is not False
    ):
        raise Rejected("Incomplete GitHub merge receipt")
    actor = record.get("merged_by") or {}
    user_id = actor.get("id") if merged and actor.get("type") == "User" else None
    return dict(
        pull_id=record["id"],
        pull=pull,
        url=f"https://github.com/{identity['repo']}/pull/{pull}",
        state="merged" if merged else record["state"],
        draft=record.get("draft"),
        merged_sha=sha,
        merged_by=user_id if number(user_id) else None,
    )
