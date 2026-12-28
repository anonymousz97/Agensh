"""Leased GitHub work. Observe after uncertain writes and never issue a merge request."""

import subprocess
import time
from contextlib import contextmanager

from sqlalchemy import or_, select

from . import approval, github_evidence, github_forge, github_pull, maintenance, repairs, staging
from .db import write
from .delivery import matches, protected_paths
from .domain import Rejected, audit
from .gitops import GitError, git, mirror_path, resolve
from .models import Attempt, Delivery, Project, Run, Task, identifier
from .sources import source_head

LEASE = 360
POLL = 90


def claim(sessions):
    now = time.time()
    due = (
        Delivery.next_sync_at <= now,
        Delivery.state.in_(("review", "rejected")),
        or_(Delivery.lease_id.is_(None), Delivery.lease_until <= now),
    )
    with sessions() as db:
        key = db.execute(
            select(Delivery.project_id, Delivery.attempt_id)
            .join(Run, Run.id == Delivery.run_id)
            .where(Run.delivery == "github", *due)
            .order_by(Delivery.next_sync_at, Delivery.attempt_id)
            .limit(1)
        ).first()
        if not key:
            return None
    with write(sessions) as db:
        maintenance.writable(db)
        db.get(Project, key.project_id, with_for_update=True)
        ticket = db.scalar(
            select(Delivery).where(Delivery.attempt_id == key.attempt_id, *due).with_for_update()
        )
        if not ticket:
            return None
        ticket.lease_id, ticket.lease_until = identifier(), now + LEASE
        ticket.next_sync_at = ticket.lease_until
        return ticket


class Superseded(Exception):
    pass


def release_unapplied(db, project, ticket, row, mirror):
    """Release only an intent whose original ref is still present under the project lock."""
    if (
        not ticket.receipt
        or ticket.receipt.get("phase") != "applying"
        or ticket.receipt.get("base_sha") != row.base_sha
        or ticket.locked_project != project.id
    ):
        return False
    try:
        if resolve(mirror, "refs/heads/" + project.base_branch) != row.base_sha:
            return False
    except (GitError, OSError, subprocess.SubprocessError):
        return False
    audit(db, project.id, "github.unapplied", "runner", ticket.receipt, row.id)
    ticket.receipt = ticket.locked_project = None
    return True


class Sync:
    def __init__(self, sessions, settings, ticket):
        self.sessions, self.settings, self.ticket = sessions, settings, ticket

    @contextmanager
    def locked(self):
        with write(self.sessions) as db:
            project = db.get(Project, self.ticket.project_id, with_for_update=True)
            ticket = db.get(Delivery, self.ticket.attempt_id, with_for_update=True)
            if (
                not ticket
                or ticket.lease_id != self.ticket.lease_id
                or ticket.lease_until <= time.time()
                or ticket.state not in ("review", "rejected")
            ):
                raise Superseded()
            row = db.get(Attempt, ticket.attempt_id, with_for_update=True)
            run = db.get(Run, ticket.run_id)
            yield db, project, ticket, row, run

    def validate(self, db, project, ticket, row, run, *, publish=False):
        if (
            not matches(ticket, row, run)
            or row.status != ticket.state
            or run.delivery != "github"
            or project.base_branch != run.github_config["base_branch"]
            or ticket.external["required_checks"] != run.github_config["required_checks"]
            or any(ticket.external.get(k) != v for k, v in run.github_config["identity"].items())
        ):
            raise Rejected("GitHub delivery no longer matches the pinned assignment")
        if not publish:
            return
        github_forge.enabled(project, run)
        if (
            row.status != "review"
            or not repairs.run_open(run)
            or not repairs.can_assign(db, self.settings, project.id, row.requested_by)
        ):
            raise Rejected("GitHub publication no longer authorized by the run or assigning operator")
        previous = db.scalars(
            select(Delivery)
            .join(Attempt, Attempt.id == Delivery.attempt_id)
            .where(
                Attempt.task_id == row.task_id, Delivery.state == "rejected", Delivery.external.is_not(None)
            )
        )
        for old in previous:
            if old.external.get("phase") == "retired":
                continue
            if (old.pull or old.external.get("phase") == "creating") and old.external.get(
                "state"
            ) != "closed":
                raise Rejected("Reconcile the previous GitHub PR before publishing its replacement")
        task = db.get(Task, row.task_id)
        if ticket.decision or ticket.external["approval_before_push"]:
            self.authorized(db, project, ticket, row, run, task)
        else:
            approval.validate_evidence(db, self.settings, row, ticket, run, task)
        approval.ensure_unlocked(db, project.id)

    def authorized(self, db, project, ticket, row, run, task, *, applied_sha=None):
        decision = ticket.decision or {}
        if (
            decision.get("policy") != "github-observe-v1"
            or not decision.get("actor")
            or decision.get("task_version") != task.version
            or decision.get("generation") != row.generation
            or decision.get("head_sha") != row.head_sha
            or decision.get("base_sha") != row.base_sha
        ):
            raise Rejected("Missing independent Factory approval for this GitHub revision")
        return approval.validate(
            db,
            self.settings,
            row,
            ticket,
            run,
            task,
            decision["actor"],
            decision["confirm_protected"],
            applied_sha=applied_sha,
        )

    def verify_local(self, project, row, ticket, *, applied_sha=None):
        mirror = mirror_path(self.settings, project)
        base = resolve(mirror, "refs/heads/" + project.base_branch)
        count, paths = github_evidence.outgoing(mirror, row.base_sha, row.head_sha)
        protected = sorted(set(paths) | set(protected_paths(mirror, row.base_sha, row.head_sha)))
        if (
            base != (applied_sha or row.base_sha)
            or resolve(mirror, "refs/heads/" + row.branch) != row.head_sha
            or count != ticket.external["commits"]
            or protected != ticket.protected_paths
            or ticket.external["approval_before_push"]
            != bool(protected or count > 1 or row.runtime == "sync")
            or (
                row.runtime == "sync"
                and not applied_sha
                and source_head(self.settings, project)
                not in (row.source_sha, ticket.external.get("merged_sha"))
            )
        ):
            raise Rejected("Source, mirror or outgoing GitHub history changed. Check the pinned revision")
        return mirror

    def intent(self, phase):
        with self.locked() as (db, project, ticket, row, run):
            self.validate(db, project, ticket, row, run, publish=phase != "closing")
            if phase == "closing":
                if row.status != "rejected" or not approval.owner(
                    db, self.settings, project.id, row.review["actor"]
                ):
                    raise Rejected("The rejecting owner no longer has permission to close the GitHub PR")
            ticket.external = {**ticket.external, "phase": phase}
            audit(
                db,
                project.id,
                "github." + phase,
                "runner",
                dict(run_id=run.id, head_sha=row.head_sha, base_sha=row.base_sha, pull=ticket.pull),
                row.id,
            )

    def publish(self, repo, project, row, run):
        phase = self.ticket.external["phase"]
        if phase == "creating":
            return github_pull.find(repo, row)
        if phase not in ("ready", "pushing") or row.status != "review":
            raise Rejected("No GitHub publication intent for this revision")
        github_forge.verify_remote(project, run.github_config)
        mirror = self.verify_local(project, row, self.ticket)
        if repo.head(project.base_branch) != row.base_sha:
            raise Rejected("GitHub base differs from the checked mirror. Sync and recheck before publication")
        head = repo.head(row.branch)
        if phase == "ready":
            if head is not None:
                raise Rejected("GitHub attempt branch already exists. Refusing to overwrite it")
            self.intent("pushing")
            repo.push(mirror, row.head_sha, row.branch)
            head = repo.head(row.branch)
        if head != row.head_sha or repo.head(project.base_branch) != row.base_sha:
            raise Rejected("Cannot confirm GitHub branch and base after push. Reconcile before continuing")
        self.intent("creating")
        return github_pull.create(repo, project, run, row, self.ticket)

    def observe(self, repo, project, row, run):
        pull = self.ticket.pull or self.publish(repo, project, row, run)
        info = github_pull.inspect(repo, project, row, self.ticket, pull)
        with self.locked() as (db, p, ticket, current, r):
            self.validate(db, p, ticket, current, r)
            if ticket.pull is None:
                ticket.pull = pull
                audit(
                    db,
                    p.id,
                    "github.published",
                    "runner",
                    dict(
                        run_id=r.id, pull=pull, url=info["url"], head_sha=row.head_sha, base_sha=row.base_sha
                    ),
                    row.id,
                )
            phase = "closing" if ticket.external.get("phase") == "closing" else "observing"
            ticket.external = {**ticket.external, **info, "phase": phase}
        if row.status == "rejected":
            if info["state"] == "merged":
                return {**info, "phase": "observing"}
            if info["state"] == "open":
                if phase == "closing" or repo.head(row.branch) != row.head_sha:
                    raise Rejected("GitHub closure uncertain or branch changed. Inspect the PR manually")
                self.intent("closing")
                repo.request("PATCH", f"/pulls/{pull}", body={"state": "closed"})
                info = github_pull.inspect(repo, project, row, self.ticket, pull)
            if info["state"] != "closed":
                raise Rejected("GitHub PR was not confirmed closed and unmerged")
        if info["state"] == "closed":
            return {**info, "phase": "closed"}
        return {
            **info,
            "checks": github_evidence.observe_checks(
                repo, row.head_sha, run.github_config["required_checks"]
            ),
            "reviews": github_evidence.reviews(repo, pull, row.head_sha),
        }

    def process(self):
        with self.locked() as (db, project, ticket, row, run):
            self.validate(db, project, ticket, row, run)
        if ticket.receipt:
            # A successful CAS can outlive the response or the SQL transaction.
            # A later remote outage must not strand an already-applied local ref.
            mirror = mirror_path(self.settings, project)
            applied = ticket.receipt["merge_sha"]
            if resolve(mirror, "refs/heads/" + project.base_branch) == applied:
                self.verify_local(project, row, ticket, applied_sha=applied)
                github_evidence.verify_merge(mirror, row, applied)
                self.commit(mirror, row, applied, replaying=True)
                return
            with self.locked() as (db, p, t, current, _):
                if not release_unapplied(db, p, t, current, mirror):
                    raise Rejected("Cannot confirm the last GitHub mirror update. Reconcile the project")
        with github_forge.connect(run) as repo:
            result = self.observe(repo, project, row, run)
            with self.locked() as (db, p, ticket, current, r):
                self.validate(db, p, ticket, current, r)
                ticket.external = {
                    **ticket.external,
                    **result,
                    "synced_at": time.time(),
                    "sync_failed": False,
                }
                ticket.external.pop("retry_at", None)
                ticket.error = None
                if result["state"] == "closed":
                    audit(
                        db,
                        p.id,
                        "github.closed",
                        "runner",
                        dict(pull=ticket.pull, head_sha=row.head_sha),
                        row.id,
                    )
                ready = (
                    current.status == "review"
                    and result["state"] == "merged"
                    and ticket.decision
                    and github_evidence.eligible(result, r, current.head_sha)
                )
            if not ready or not self.apply(repo, project, row, ticket, run):
                self.finish(None)

    def apply(self, repo, project, row, ticket, run):
        sha = ticket.external["merged_sha"]
        mirror = self.verify_local(project, row, ticket)
        repo.fetch(mirror, sha)
        github_evidence.verify_merge(mirror, row, sha)
        # Fetch can be slow. Never accept on a review or check that changed in the meantime.
        required = run.github_config["required_checks"]
        checks = (
            github_evidence.observe_checks(repo, row.head_sha, required)
            if required
            else ticket.external["checks"]
        )
        reviews = github_evidence.reviews(repo, ticket.pull, row.head_sha)
        fresh = github_pull.inspect(repo, project, row, ticket, ticket.pull)
        if fresh["merged_sha"] != sha or repo.head(project.base_branch) != sha:
            raise Rejected("GitHub base moved beyond the verified merge. Reconcile the repository")
        with self.locked() as (db, p, t, current, run):
            self.validate(db, p, t, current, run)
            t.external = {
                **t.external,
                **fresh,
                "checks": checks,
                "reviews": reviews,
                "synced_at": time.time(),
            }
            if not github_evidence.eligible(t.external, run, current.head_sha):
                return False
            self.authorized(db, p, t, current, run, db.get(Task, row.task_id))
            approval.ensure_unlocked(db, p.id)
            t.locked_project = p.id
            t.receipt = dict(
                phase="applying",
                decision_id=t.decision["id"],
                pull=t.pull,
                head_sha=row.head_sha,
                base_sha=row.base_sha,
                merge_sha=sha,
                merged_by=fresh["merged_by"],
                review_id=reviews["review_id"],
            )
            audit(db, p.id, "github.applying", "runner", t.receipt, row.id)
        self.commit(mirror, row, sha)
        return True

    def commit(self, mirror, row, sha, *, replaying=False):
        # Commit the intent first. A crash after update-ref must recognize the same merge on restart.
        with self.locked() as (db, p, t, current, run):
            self.validate(db, p, t, current, run)
            if (
                t.locked_project != p.id
                or not t.decision
                or not t.receipt
                or t.receipt["phase"] != "applying"
                or t.receipt["decision_id"] != t.decision["id"]
                or t.receipt["pull"] != t.pull
                or t.receipt["head_sha"] != row.head_sha
                or t.receipt["base_sha"] != row.base_sha
                or t.receipt["merge_sha"] != sha
                or t.external.get("merged_sha") != sha
                or t.external.get("merged_by") != t.receipt["merged_by"]
                or not github_evidence.eligible(t.external, run, row.head_sha)
                or t.external["reviews"]["review_id"] != t.receipt["review_id"]
            ):
                raise Rejected("GitHub integration receipt no longer matches the verified revision")
            task = db.get(Task, current.task_id, with_for_update=True)
            chain = self.authorized(db, p, t, current, run, task, applied_sha=sha if replaying else None)
            ref = "refs/heads/" + p.base_branch
            if not replaying:
                git(mirror, "update-ref", ref, sha, row.base_sha)
            if resolve(mirror, ref) != sha:
                raise Rejected("GitHub mirror integration unconfirmed")
            t.receipt = {**t.receipt, "phase": "merged", "confirmed_at": time.time()}
            t.state = "merged"
            t.external = {**t.external, "phase": "accepted", "sync_failed": False}
            t.error = t.lease_id = t.lease_until = t.next_sync_at = t.locked_project = None
            current.review = {**t.decision, "merge_sha": sha, "pull": t.pull}
            current.status = "accepted"
            task.accepted_attempt_id = current.id
            task.status, task.version, task.updated_at = "done", task.version + 1, time.time()
            staging.accept(db, chain, current)
            audit(db, p.id, "delivery.accepted", t.decision["actor"], current.review, current.id)

    def finish(self, error, *, refused=None):
        with self.locked() as (db, p, t, row, run):
            if error and error != t.error:
                audit(db, p.id, "github.blocked", "runner", dict(reason=error, pull=t.pull), row.id)
            t.error = error
            t.external = {**t.external, "sync_failed": bool(error)}
            t.lease_id = t.lease_until = None
            if refused:
                # Only an explicit refusal (or a request never sent) permits retrying a write.
                # On a lost acknowledgement keep the original intent and reconcile by reading.
                if refused.method == "POST":
                    t.external["phase"] = "pushing"
                elif refused.method == "PATCH":
                    t.external["phase"] = "observing"
                t.next_sync_at = refused.retry_at
                if refused.retry_at:
                    t.external["retry_at"] = refused.retry_at
                else:
                    t.external.pop("retry_at", None)
                return
            if error and t.receipt and t.locked_project == p.id:
                release_unapplied(db, p, t, row, mirror_path(self.settings, p))
            if (
                t.decision
                and not t.receipt
                and not approval.owner(db, self.settings, p.id, t.decision["actor"])
            ):
                t.decision = None
                t.external = {**t.external, "approved": False}
            if t.next_sync_at != 0:
                done = not error and (
                    t.external["state"] == "closed"
                    or (t.state == "rejected" and t.external["state"] == "merged")
                )
                held = (
                    t.external.get("phase") == "ready"
                    and t.external.get("approval_before_push")
                    and not t.decision
                )
                t.next_sync_at = (
                    None
                    if done or held or (not t.receipt and not repairs.run_open(run))
                    else time.time() + POLL
                )


def advance(sessions, settings):
    ticket = claim(sessions)
    if not ticket:
        return
    job = Sync(sessions, settings, ticket)
    try:
        try:
            job.process()
        except github_forge.Refused as failure:
            job.finish(str(failure), refused=failure)
        except Rejected as failure:
            job.finish(str(failure)[:500])
        except Exception:
            job.finish("Could not confirm GitHub operation. Inspect the pinned PR and synchronize again")
    except Superseded:
        return
