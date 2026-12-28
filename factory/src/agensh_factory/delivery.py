"""Check a pinned revision. GitHub publication begins only after the review transaction commits."""

import subprocess
from fnmatch import fnmatchcase

from . import checkpoints, isolated_ci, repairs, stack, staging, verification
from . import forge_policy as policy
from .db import write
from .domain import Rejected, audit
from .execution import Unconfirmed
from .gitops import GitError, git, mirror_path, redact, resolve
from .models import PR_DELIVERIES, Delivery, Task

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
        and run.delivery in PR_DELIVERIES
        and ((delivery.external or {}).get("provider") == "github") == (run.delivery == "github")
        and delivery.generation == row.generation
        and delivery.attempt_id == row.id
        and delivery.project_id == row.project_id == run.project_id
        and delivery.run_id == row.run_id == run.id
        and delivery.base_sha == row.base_sha
        and delivery.head_sha == row.head_sha
        and row.branch == "factory/" + row.id
    )


def validate_merge(db, settings, row, task, run):
    from . import continuations
    from .github_evidence import eligible

    ticket = db.get(Delivery, row.id)
    if ticket and ticket.external is not None and not isinstance(ticket.external, dict):
        raise Rejected("Invalid PR evidence")
    if not matches(ticket, row, run) or ticket.state != "merged" or not ticket.pull:
        raise Rejected("A confirmed PR merge is required")
    continuations.delivery_checks(db, settings, row, run)
    receipt = ticket.receipt or {}
    decision = ticket.decision or {}
    if not isinstance(receipt, dict) or not isinstance(decision, dict):
        raise Rejected("Invalid merge receipt")
    expected = {**decision, "pull": ticket.pull, "merge_sha": receipt.get("merge_sha")}
    if staging.integrated(run, task):
        expected["integration_id"] = row.id
    if (
        receipt.get("phase") != "merged"
        or not decision.get("id")
        or not decision.get("actor")
        or decision.get("head_sha") != row.head_sha
        or decision.get("generation") != row.generation
        or decision.get("base_sha") != row.base_sha
        or receipt.get("base_sha") != row.base_sha
        or receipt.get("pull") != ticket.pull
        or not receipt.get("review_id")
        or (ticket.protected_paths and not decision.get("confirm_protected"))
        or receipt.get("decision_id") != decision["id"]
        or receipt.get("head_sha") != row.head_sha
        or not receipt.get("merge_sha")
        or row.review != expected
    ):
        raise Rejected("Delivery receipt does not match the reviewed revision")
    if run.delivery == "github":
        evidence = ticket.external or {}
        try:
            approved = eligible(evidence, run, row.head_sha)
        except (KeyError, TypeError, AttributeError):
            approved = False
        if (
            not approved
            or evidence.get("merged_sha") != receipt["merge_sha"]
            or evidence.get("merged_by") != receipt.get("merged_by")
            or receipt.get("review_id") != (evidence.get("reviews") or {}).get("review_id")
        ):
            raise Rejected("GitHub review evidence changed")
    return [receipt["review_id"], receipt.get("merged_by"), ticket.protected_paths]


def gates(settings, delivery, run, checks):
    rules = policy.rules(settings)

    def result(items, sha):
        if run.workflow != "manual" or run.delivery == "github":
            image = ((run.preflight or {}).get("docker") or {}).get("ci_image_id")
            if not image or any(
                not isinstance(item, dict) or item.get("source") != "docker" or item.get("image_id") != image
                for item in items or []
            ):
                return "pending"
        return rules.check_result(run.checks, items, sha)

    base = result(delivery.base_checks, delivery.base_sha)
    head = result(checks, delivery.head_sha)
    return {policy.BASE: base, policy.HEAD: head}


def before_agent(runner, run, row, project, base):
    """Check the private forge and close only the rejected PR being explicitly revised."""
    prior = None
    if (row.flow or {}).get("kind") == "revision":
        from .continuations import source_for

        with write(runner.sessions) as db:
            active, run = runner.assignment(db, row.id, row.generation)
            if active.cancel_requested:
                raise Rejected("Revision cancelled before checking the previous pull")
            source = source_for(db, runner.settings, project, db.get(Task, row.task_id), run, active.flow)
            prior = db.get(Delivery, source.id)
            if not prior or not prior.pull or prior.decision or prior.receipt or prior.locked_project:
                raise Rejected("Previous pull request is not safe to supersede")
    with stack.connect(runner.settings, run) as repo:
        if repo.head(project.base_branch) != base:
            raise Rejected("Gitea base changed before assignment")
        policy.verify_protection(repo, project.base_branch)
        if prior:
            old = repo.get(f"/pulls/{prior.pull}")
            if (
                old.get("merged") is not False
                or old.get("state") not in ("open", "closed")
                or old["user"]["login"] != repo.owner["username"]
                or old["head"]["ref"] != "factory/" + prior.attempt_id
                or old["base"]["ref"] != project.base_branch
                or old["head"]["sha"] != prior.head_sha
                or old["base"]["sha"] != base
            ):
                raise Rejected("Refusing to close a changed pull request")
            runner.checkpoint(row.id, row.generation)
            try:
                policy.close_unmerged(repo, prior.pull, prior.head_sha, base, project.base_branch, old)
            except Exception as exc:
                raise Unconfirmed("Cannot confirm closure of the rejected pull request") from exc
            with write(runner.sessions) as db:
                runner.assignment(db, row.id, row.generation)
                audit(
                    db,
                    project.id,
                    "delivery.superseded",
                    "runner",
                    dict(previous_id=prior.attempt_id, pull=prior.pull, head_sha=prior.head_sha),
                    row.id,
                )


def check_base(runner, run, row, path, base):
    """An ineligible base must stop the metered assignment before it starts."""
    checks = isolated_ci.run_suite(runner, run, row, path, base, base=True)
    if policy.rules(runner.settings).check_result(run.checks, checks, base) != "success":
        raise ValueError("PR base checks failed. Inspect the filtered base-check logs before retrying")
    return checks


def queue_github(runner, db, project, run, row, delivery, mirror):
    """Only a final verified candidate can leave the private mirror."""
    from .github_evidence import outgoing

    count, paths = outgoing(mirror, row.base_sha, row.head_sha)
    delivery.protected_paths = sorted(set(delivery.protected_paths) | set(paths))
    delivery.state = "review"
    verification.publish(runner, db, row, project, run)
    if row.status != "review":
        raise Rejected("Only a verified final revision can publish to GitHub")
    hold = bool(delivery.protected_paths or count > 1 or row.runtime == "sync")
    delivery.external = {
        **delivery.external,
        "phase": "ready",
        "commits": count,
        "approval_before_push": hold,
    }
    delivery.next_sync_at = None if hold else 0
    audit(
        db,
        project.id,
        "github.ready",
        "runner",
        dict(run_id=run.id, head_sha=row.head_sha, approval_before_push=hold),
        row.id,
    )


def stage(runner, run, row, project, task, path, base, head, branch, *, base_checks=None):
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
    if run.delivery == "github":
        from .github_forge import enabled

        enabled(project, run)
        delivery.external = dict(
            provider="github",
            **run.github_config["identity"],
            state="unpublished",
            required_checks=run.github_config["required_checks"],
        )
    runner.checkpoint(row.id, row.generation)
    with write(runner.sessions) as db:
        active, _ = runner.assignment(db, row.id, row.generation)
        if active.cancel_requested or active.base_sha != base or active.branch != branch:
            raise Rejected("Revision or command changed before delivery")
        if checkpoints.resumed(active):
            checkpoints.verify_child(db, settings, project, task, run, active)
            if head != active.flow["head_sha"]:
                raise Rejected("PR revision differs from the checkpoint")
        elif pinned := active.repair or active.flow:
            repairs.verify_pin(settings, project, pinned)
        try:
            git(path, "push", str(mirror), f"{head}:refs/heads/{branch}", timeout=60)
        except (GitError, OSError, subprocess.SubprocessError) as error:
            raise Unconfirmed("Cannot confirm private attempt branch after push") from error
        active.head_sha = head
        db.add(delivery)
    if base_checks is None:
        base_checks = isolated_ci.run_suite(runner, run, row, path, base, base=True)
    with write(runner.sessions) as db:
        runner.assignment(db, row.id, row.generation)
        db.get(Delivery, row.id).base_checks = base_checks
    checks = isolated_ci.run_suite(runner, run, active, path, head)
    runner.checkpoint(row.id, row.generation)
    with write(runner.sessions) as db:
        active, run = runner.assignment(db, row.id, row.generation)
        active.checks = checks
        delivery = db.get(Delivery, row.id)
        if not matches(delivery, active, run) or active.cancel_requested:
            raise Rejected("Delivery no longer matches its assignment")
        results = gates(settings, delivery, run, checks)
        passed = all(state == "success" for state in results.values())
        head_failed = results == {policy.BASE: "success", policy.HEAD: "failure"}
        if active.independent_qa:
            # Do not ask for a PR review of an unverified change or partial plan.
            # Both the author branch and the tested branch have their own isolated CI.
            current_task = db.get(Task, active.task_id)
            if passed:
                verification.assess(db, settings, active, project, current_task, run)
                tester = verification.is_tester(active)
                partial = staging.integrated(run, current_task) and current_task.plan_step < len(
                    staging.active_plan(db, current_task, run).steps
                )
                if active.independent_qa and (not tester or partial):
                    delivery.state = "staged" if tester else "tested"
                    verification.publish(runner, db, active, project, run)
                    return
            elif verification.is_tester(active) and head_failed:
                delivery.state = "blocked"
                active.error = delivery.error = "Isolated acceptance checks failed during verification"
                verification.suite_failed(runner, db, active, current_task, run.checks)
                return
        repairable = head_failed and repairs.eligible(active, task, checks, run.checks, base, head)
        if run.delivery == "github":
            if passed:
                queue_github(runner, db, project, run, active, delivery, mirror)
            else:
                delivery.state = "blocked"
                active.error = delivery.error = (
                    "Required checks did not pass on both the base and proposed revision"
                )
                repairs.after_checks(runner, db, active, project, run, repairable=repairable)
            return
        delivery.state = "publishing"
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
        current.state = "review" if passed else "blocked"
        if not passed:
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
        if passed:
            verification.publish(runner, db, active, project, run)
        else:
            repairs.after_checks(runner, db, active, project, run, repairable=repairable)
