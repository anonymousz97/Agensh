"""One outstanding integration per project. A recorded merge request is only reconciled, never replayed."""

import hashlib
import time
from contextlib import contextmanager

from sqlalchemy import and_, or_, select

from . import approval, stack
from . import forge_policy as policy
from .delivery import matches, protected_paths
from .domain import Rejected, audit
from .forge import Forge, Refused, api
from .gitops import integrate, mirror_path, resolve
from .models import Attempt, Delivery, Project, Run, Task, identifier
from .sources import source_head

LEASE = 240


def claim(sessions):
    now = time.time()
    with sessions.begin() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        owned = select(Delivery.locked_project).where(Delivery.locked_project.is_not(None))
        ready = or_(
            and_(Delivery.state == "queued", Delivery.project_id.not_in(owned)),
            and_(
                Delivery.state.in_(["integrating", "unknown"]),
                Delivery.locked_project.is_not(None),
                Delivery.lease_until <= now,
            ),
        )
        candidate = db.execute(
            select(Delivery.project_id, Delivery.attempt_id)
            .where(ready)
            .order_by(Delivery.updated_at, Delivery.attempt_id)
            .limit(1)
        ).first()
        if not candidate:
            return None
        db.get(Project, candidate.project_id, with_for_update=True)
        item = db.scalar(
            select(Delivery).where(Delivery.attempt_id == candidate.attempt_id, ready).with_for_update()
        )
        if not item:
            return None
        item.locked_project = item.project_id
        item.lease_id, item.lease_until = identifier(), now + LEASE
        item.state = "integrating"
        return item


class LostLease(Exception):
    pass


class Integration:
    def __init__(self, sessions, settings, ticket):
        self.sessions = sessions
        self.settings = settings
        self.ticket = ticket
        self.decision = ticket.decision
        self.actor = self.decision["actor"]

    @contextmanager
    def locked(self):
        with self.sessions.begin() as db:
            if db.get_bind().dialect.name == "sqlite":
                db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            project = db.get(Project, self.ticket.project_id, with_for_update=True)
            current = db.get(Delivery, self.ticket.attempt_id, with_for_update=True)
            if (
                not current
                or current.lease_id != self.ticket.lease_id
                or current.state != "integrating"
                or current.locked_project != project.id
                or current.lease_until <= time.time()
            ):
                raise LostLease()
            row = db.get(Attempt, current.attempt_id, with_for_update=True)
            yield db, project, current, row

    def load(self, *, receipt=None):
        with self.locked() as (db, project, current, row):
            run = db.get(Run, current.run_id)
            task = db.get(Task, row.task_id)
            if (
                not matches(current, row, run)
                or row.status != "accepting"
                or task.status != "review"
                or current.decision != self.decision
                or task.version != self.decision["task_version"]
                or self.decision["head_sha"] != row.head_sha
                or self.decision["base_sha"] != row.base_sha
                or self.decision["generation"] != row.generation
            ):
                raise Rejected("The requested revision is stale")
            if not current.receipt:
                approval.validate(
                    db, self.settings, row, current, run, task, self.actor, self.decision["confirm_protected"]
                )
            if receipt:
                current.receipt = receipt
                audit(db, project.id, "integration.requested", self.actor, receipt, row.id)
            current.lease_until = time.time() + LEASE
            return project, run, row

    def verify_source(self, project, row):
        mirror = mirror_path(self.settings, project)
        if (
            resolve(mirror, project.base_branch) != row.base_sha
            or resolve(mirror, row.branch) != row.head_sha
        ):
            raise Rejected("Mirror or branch changed. Reject this revision and re-run on the current base")
        if row.runtime == "sync" and row.source_sha != source_head(self.settings, project):
            raise Rejected("Source changed since the sync. Request a fresh sync")
        if protected_paths(mirror, row.base_sha, row.head_sha) != self.ticket.protected_paths:
            raise Rejected("Protected paths changed since review")

    def send(self, repo, project, run, row):
        self.verify_source(project, row)
        path = self.settings.data / "runs" / run.id
        key = "reviewer-" + hashlib.sha256(self.actor.encode()).hexdigest()
        account = stack.create_account(path, stack.container(run), key)
        login = account["username"]
        policy.invite(repo, login)
        pull = self.ticket.pull
        policy.ready(repo, pull, row.head_sha, row.base_sha)
        review_id = policy.approval(self.settings, repo, pull, row.head_sha, login)
        if not review_id:
            with api(repo.origin, account) as client:
                peer = Forge(repo.origin, repo.owner, client)
                policy.approve(peer, pull, row.head_sha, f"Factory approval {self.decision['id']}")
            review_id = policy.approval(self.settings, repo, pull, row.head_sha, login)
        if not review_id:
            raise Rejected("Gitea has no current independent approval")
        policy.status(repo, row.head_sha, policy.REVIEW, "success")

        def before_send():
            self.verify_source(project, row)
            self.load(
                receipt=dict(
                    phase="requested",
                    at=time.time(),
                    decision_id=self.decision["id"],
                    pull=pull,
                    head_sha=row.head_sha,
                    base_sha=row.base_sha,
                    review_id=review_id,
                )
            )

        policy.merge(
            self.settings,
            repo,
            pull,
            row.head_sha,
            row.base_sha,
            row.branch,
            project.base_branch,
            login,
            review_id,
            before_send=before_send,
        )

    def withdraw(self, repo, project, row, record, decision):
        with self.sessions() as db:
            if not approval.owner(db, self.settings, project.id, decision["actor"]):
                raise Rejected("Withdrawal authority expired. A current owner must request it again")
        if (
            record["head"]["sha"] != row.head_sha
            or record["base"]["ref"] != project.base_branch
            or record["head"]["ref"] != row.branch
            or record["user"]["login"] != repo.owner["username"]
        ):
            raise Rejected("Cannot confirm the PR identity for withdrawal")
        policy.close_unmerged(repo, self.ticket.pull, row.head_sha, row.base_sha, project.base_branch, record)
        with self.locked() as (db, project, current, active):
            task = db.get(Task, row.task_id, with_for_update=True)
            if active.status != "accepting" or task.status != "review" or active.head_sha != row.head_sha:
                raise Rejected("The assignment changed during withdrawal")
            current.receipt = {**current.receipt, "phase": "withdrawn", "confirmed_at": time.time()}
            current.state = "rejected"
            current.error = current.lease_id = current.locked_project = current.lease_until = None
            active.review = decision
            active.status = "rejected"
            task.status, task.version, task.updated_at = "failed", task.version + 1, time.time()
            audit(db, project.id, "integration.withdrawn", decision["actor"], decision, row.id)

    def reconcile(self, repo, project, row):
        record = repo.get(f"/pulls/{self.ticket.pull}")
        request = (self.ticket.receipt or {}).get("withdrawal")
        if request and record.get("merged") is False:
            self.withdraw(repo, project, row, record, request)
            return
        if (
            not record.get("merged")
            or record.get("merge_commit_sha") != row.head_sha
            or record["head"]["sha"] != row.head_sha
            or record["base"]["ref"] != project.base_branch
            or (record.get("merged_by") or {}).get("login") != repo.owner["username"]
        ):
            raise Rejected("Merge unconfirmed. Check Gitea before any new integration")
        if repo.head(project.base_branch) != row.head_sha:
            raise Rejected("Gitea base not yet confirmed at the merged revision")
        issue = f"/issues/{self.ticket.issue}"
        if repo.get(issue)["state"] != "closed":
            repo.request("PATCH", issue, data={"state": "closed"})
        with self.locked() as (db, project, current, active):
            task = db.get(Task, row.task_id, with_for_update=True)
            if (
                not current.receipt
                or current.receipt["decision_id"] != self.decision["id"]
                or current.receipt["head_sha"] != row.head_sha
                or active.status != "accepting"
                or not matches(current, active, db.get(Run, current.run_id))
                or task.version != self.decision["task_version"]
                or task.status != "review"
            ):
                raise Rejected("Stored intent no longer matches the merged PR")
            from . import product, staging

            chain = staging.review(db, self.settings, project, db.get(Run, current.run_id), task, active)
            product.signoff(db, active, self.actor, decision=current.decision)
            sha = integrate(self.settings, project, active)
            current.receipt = {
                **current.receipt,
                "phase": "merged",
                "merge_sha": sha,
                "confirmed_at": time.time(),
            }
            current.state = "merged"
            current.error = current.locked_project = current.lease_id = current.lease_until = None
            active.review = {**current.decision, "merge_sha": sha, "pull": current.pull}
            active.status = "accepted"
            task.accepted_attempt_id = active.id
            task.status, task.version, task.updated_at = "done", task.version + 1, time.time()
            staging.accept(db, chain, active)
            audit(db, project.id, "delivery.accepted", self.actor, active.review, active.id)

    def failure(self, error):
        with self.locked() as (db, project, current, row):
            message = (
                str(error)
                if isinstance(error, Rejected)
                else "Integration operation failed. Verify the private runner log"
            )
            current.error = message[:500]
            # A timeout after submission may conceal a successful merge. Never send it twice.
            uncertain = bool(current.receipt)
            if isinstance(error, Refused) and self.merging and not self.ticket.receipt:
                uncertain = False
            if uncertain:
                current.state = "unknown"
                current.lease_until = time.time() + 10
            else:
                # No merge is outstanding. The audit retains the previous decision.
                # A new independent owner may now assess and approve this revision.
                current.decision = None
                current.receipt = None
                current.state = "review"
                row.status = "review"
                current.locked_project = current.lease_id = current.lease_until = None
            audit(
                db,
                project.id,
                "integration.unknown" if uncertain else "integration.blocked",
                "runner",
                {"reason": current.error, "decision_id": self.decision["id"]},
                row.id,
            )

    def apply(self):
        self.merging = False
        try:
            project, run, row = self.load()
            with stack.connect(self.settings, run) as repo:
                if not self.ticket.receipt:
                    self.merging = True
                    self.send(repo, project, run, row)
                    self.merging = False
                self.reconcile(repo, project, row)
        except LostLease:
            return
        except Exception as error:
            try:
                self.failure(error)
            except LostLease:
                return


def advance(sessions, settings):
    ticket = claim(sessions)
    if ticket:
        Integration(sessions, settings, ticket).apply()
