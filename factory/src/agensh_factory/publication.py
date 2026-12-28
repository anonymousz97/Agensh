"""Read back external effects after a receiver crash. This path cannot approve a delivery."""

import re

from . import isolated_ci, stack
from .delivery import matches
from .domain import Rejected
from .execution import Unconfirmed
from .git_read import SHA, read
from .gitops import GitError, mirror_path
from .models import PR_DELIVERIES, Delivery, Project, Run


def mirror(settings, project, row):
    if not row.branch:
        return None
    if row.branch != "factory/" + row.id:
        raise Rejected("Unexpected attempt branch identity")
    ref = "refs/heads/" + row.branch
    try:
        raw = (
            read(
                mirror_path(settings, project),
                "for-each-ref",
                "--format=%(refname)%09%(objectname)",
                ref,
                limit=512,
            )
            .decode()
            .strip()
        )
    except (GitError, OSError, UnicodeError):
        raise Rejected("Cannot inspect the private attempt branch") from None
    if not raw and not row.head_sha:
        return None
    name, _, head = raw.partition("\t")
    known = row.head_sha or (row.checkout or {}).get("sha")
    if name != ref or not SHA.fullmatch(head) or not known or head != known:
        raise Rejected("Private attempt branch no longer matches the recorded revision")
    return head


def find_pull(repo, row, ticket):
    if ticket.pull:
        return repo.get("/pulls/" + str(ticket.pull))
    seen = set()
    matched = None
    # A POST may have succeeded without returning its PR number. Read all
    # pages, including closed PRs, rather than sending another create request.
    for page in range(1, 101):
        items = repo.get("/pulls", params={"state": "all", "limit": 50, "page": page})
        if not isinstance(items, list):
            raise Rejected("Unexpected PR listing")
        if not items:
            return matched
        for item in items:
            number = item["number"]
            if number in seen:
                raise Rejected("PR listing changed during reconciliation")
            seen.add(number)
            if item["head"]["ref"] == row.branch:
                if matched is not None:
                    raise Rejected("Multiple PRs for this attempt branch")
                matched = item
    raise Rejected("PR listing exceeds reconciliation limit")


def verify(repo, pr, project, row):
    if (
        pr["head"]["ref"] != row.branch
        or pr["head"]["sha"] != row.head_sha
        or pr["base"]["ref"] != project.base_branch
        or pr["user"]["login"] != repo.owner["username"]
        or pr.get("merged") is not False
        or ("attempt " + row.id) not in (pr.get("body") or "")
        or pr["state"] not in ("open", "closed")
    ):
        raise Rejected("Cannot identify an unmerged PR for this generation")
    issue = re.search(r"Refs #(\d+)\s*$", pr["body"])
    if not issue:
        raise Rejected("PR task link is missing")
    return int(issue.group(1))


def inspect_pull(settings, run, project, row, ticket, close_unmerged):
    with stack.connect(settings, run) as repo:
        state = repo.get("")
        if (
            not state.get("private")
            or state.get("full_name") != repo.repo
            or state.get("id") != run.preflight["gitea"]["repository_id"]
        ):
            raise Rejected("Private run repository identity changed")
        base = repo.head(project.base_branch)
        head = repo.head(row.branch)
        if not base or base == row.head_sha or head not in (None, row.head_sha):
            raise Rejected("Gitea branch moved or may already be integrated")
        pr = find_pull(repo, row, ticket)
        if not pr:
            return
        issue = verify(repo, pr, project, row)
        if head != row.head_sha or ticket.issue not in (None, issue):
            raise Rejected("Pull request evidence does not match the stored delivery")
        number = pr["number"]
        path = f"/pulls/{number}"
        if pr["state"] == "open":
            if not close_unmerged:
                raise Rejected(
                    f"PR #{number} remains open. Inspect and specify --close-unmerged-pr to close it"
                )
            repo.request("PATCH", path, data={"state": "closed"})
        observed = repo.get(path)
        if (
            verify(repo, observed, project, row) != issue
            or observed["state"] != "closed"
            or repo.head(project.base_branch) != base
        ):
            raise Rejected("Cannot confirm an unmerged close")
        ticket.pull = number
        ticket.issue = issue


def reconcile(db, settings, row, detail, *, close_unmerged):
    project = db.get(Project, row.project_id)
    head = mirror(settings, project, row)
    detail["mirror_head"] = head
    if head:
        row.head_sha = head
    run = db.get(Run, row.run_id) if row.run_id else None
    ticket = db.get(Delivery, row.id, with_for_update=True)
    if not ticket and (not run or run.delivery not in PR_DELIVERIES):
        return
    if not run or run.project_id != project.id or not row.generation:
        raise Rejected("Cannot identify the CI assignment")
    try:
        if isolated_ci.remaining(run, row):
            raise Rejected("Isolated CI still present. Inspect containers before retry")
    except Unconfirmed:
        raise Rejected("Cannot confirm isolated CI shutdown") from None
    if ticket:
        if (
            not matches(ticket, row, run)
            or ticket.state not in ("checking", "publishing", "unknown")
            or ticket.decision
            or ticket.receipt
            or ticket.locked_project
        ):
            raise Rejected("The delivery requires a separate integration reconciliation")
        if run.delivery == "github":
            if ticket.pull or ticket.next_sync_at is not None:
                raise Rejected("Reconcile the GitHub publication separately")
        elif ticket.state != "checking":
            try:
                inspect_pull(settings, run, project, row, ticket, close_unmerged)
            except (KeyError, TypeError, AttributeError, IndexError):
                raise Rejected("Gitea returned incomplete publication evidence") from None
        detail.update(pull=ticket.pull, issue=ticket.issue)
        ticket.state = "blocked"
        ticket.error = "Reconciled interrupted delivery. No merge was authorized"
