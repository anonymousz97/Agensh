"""Publish a revision and its evidence. No Gitea operation here can merge the PR."""

import subprocess
from fnmatch import fnmatchcase

from . import forge_policy as policy
from . import isolated_ci, repairs, stack
from .db import write
from .domain import Rejected, audit
from .execution import Unconfirmed
from .gitops import GitError, git, mirror_path, redact, resolve
from .models import Delivery

PROTECTED = ("CODEOWNERS", ".github/**", ".gitea/**", "AGENTS.md", "**/AGENTS.md", ".gitmodules")


def protected_paths(repository, base, head):
    raw = git(
        repository,
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--name-only",
        "--no-renames",
        "-z",
        base,
        head,
        "--",
    )
    paths = [p for p in raw.split("\0") if p]
    if not paths or len(paths) > 1000:
        raise Rejected("A PR requires between 1 and 1000 changed paths")
    return [p for p in paths if any(fnmatchcase(p, pattern) for pattern in PROTECTED)]


def issue(repo, task, row):
    marker = f"[task {task.id}]"
    reported = repo.get("/issues", params={"q": task.id, "type": "issues", "state": "all", "limit": 50})
    for item in reported:
        if item.get("title", "").startswith(marker) and item["user"]["login"] == repo.owner["username"]:
            return item["number"]
    created = repo.request(
        "POST",
        "/issues",
        data={
            "title": marker + " " + redact(task.title),
            "body": f"Factory task {task.id} / version {row.request_version}\n\n" + redact(task.criteria),
        },
    )
    return created["number"]


def matches(delivery, row, run):
    return (
        delivery
        and run
        and run.delivery == "gitea"
        and delivery.generation == row.generation
        and delivery.attempt_id == row.id
        and delivery.project_id == row.project_id == run.project_id
        and delivery.run_id == row.run_id == run.id
        and delivery.base_sha == row.base_sha
        and delivery.head_sha == row.head_sha
        and row.branch == "factory/" + row.id
    )


def gates(settings, delivery, run, checks):
    rules = policy.rules(settings)
    base = rules.check_result(run.checks, delivery.base_checks, delivery.base_sha)
    head = rules.check_result(run.checks, checks, delivery.head_sha)
    return {policy.BASE: base, policy.HEAD: head}


def stage(runner, run, row, project, task, path, base, head, branch):
    settings = runner.settings
    if base == head or git(path, "merge-base", base, head) != base:
        raise Rejected("The PR requires a change descending from its checked base")
    mirror = mirror_path(settings, project)
    delivery = Delivery(
        attempt_id=row.id,
        project_id=project.id,
        run_id=run.id,
        generation=row.generation,
        base_sha=base,
        head_sha=head,
        protected_paths=protected_paths(path, base, head),
        state="checking",
    )
    runner.checkpoint(row.id, row.generation)
    with write(runner.sessions) as db:
        active, _ = runner.assignment(db, row.id, row.generation)
        if active.cancel_requested or active.base_sha != base or active.branch != branch:
            raise Rejected("Revision or command changed before delivery")
        if active.repair:
            repairs.verify_pin(settings, project, active.repair)
        try:
            git(path, "push", str(mirror), f"{head}:refs/heads/{branch}", timeout=60)
        except (GitError, OSError, subprocess.SubprocessError) as error:
            raise Unconfirmed("Cannot confirm private attempt branch after push") from error
        active.head_sha = head
        db.add(delivery)
    base_checks = isolated_ci.run_suite(runner, run, row, path, base, base=True)
    with write(runner.sessions) as db:
        runner.assignment(db, row.id, row.generation)
        db.get(Delivery, row.id).base_checks = base_checks
    checks = isolated_ci.run_suite(runner, run, row, path, head)
    runner.checkpoint(row.id, row.generation)
    with write(runner.sessions) as db:
        active, _ = runner.assignment(db, row.id, row.generation)
        active.checks = checks
        delivery = db.get(Delivery, row.id)
        delivery.state = "publishing"
    results = gates(settings, delivery, run, checks)
    repairable = results[policy.BASE] == "success" and repairs.eligible(
        row, task, checks, run.checks, base, head
    )
    if resolve(mirror, project.base_branch) != base or resolve(mirror, branch) != head:
        raise Rejected("Private mirror changed during CI. Re-run on the current base")
    with stack.connect(settings, run) as repo:
        if repo.head(project.base_branch) != base:
            raise Rejected("The run's main branch is stale. Start a fresh run")
        policy.verify_protection(repo, project.base_branch)
        runner.checkpoint(row.id, row.generation)
        try:
            number = issue(repo, task, row)
            repo.push(mirror, head, branch)
            runner.checkpoint(row.id, row.generation)
            pull = policy.open_pull(
                repo,
                project.base_branch,
                branch,
                redact(task.title),
                f"Factory task {task.id} · attempt {row.id} · revision {row.request_version}\n\nRefs #{number}",
            )
            with write(runner.sessions) as db:
                runner.assignment(db, row.id, row.generation)
                current = db.get(Delivery, row.id)
                current.issue, current.pull = number, pull
            record = policy.ready(repo, pull, head, base)
            for context, state in {**results, policy.REVIEW: "pending"}.items():
                policy.status(repo, head, context, state)
            if repairable:
                # A later attempt can produce the same SHA. Close this failed PR
                # before sharing the revision with another assignment.
                if record["head"]["ref"] != branch or record["base"]["ref"] != project.base_branch:
                    raise Rejected("Pull refs changed before closing the failed pull request")
                policy.close_unmerged(repo, pull, head, base, project.base_branch, record)
        except Exception as error:
            # A cancellation or transport error here can leave a branch or PR
            # on the forge even when the number never reached this transaction.
            raise Unconfirmed(
                "Cannot confirm Gitea publication. Inspect the attempt branch before retry"
            ) from error
    runner.checkpoint(row.id, row.generation)
    with write(runner.sessions) as db:
        current = db.get(Delivery, row.id)
        active, run = runner.assignment(db, row.id, row.generation)
        if not matches(current, active, run) or active.cancel_requested:
            raise Rejected("Delivery no longer matches its assignment")
        ok = all(state == "success" for state in results.values())
        current.state = "review" if ok else "blocked"
        if not ok:
            active.error = current.error = (
                "Required checks did not pass on both the base and proposed revision"
            )
        audit(
            db,
            project.id,
            "delivery.published",
            "runner",
            dict(
                issue=number,
                pull=pull,
                base_sha=base,
                head_sha=head,
                run_id=run.id,
                gates=results,
                closed_failed_pull=repairable,
            ),
            row.id,
        )
        if ok:
            runner.finish(db, active, "review")
        else:
            repairs.after_checks(runner, db, active, project, run, repairable=repairable)
