"""Project opt-in for using the worker account. Only the worker contacts GitHub."""

import time

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .delivery import matches
from .domain import Rejected, audit
from .github_evidence import history
from .github_forge import NAME
from .gitops import mirror_path
from .models import Attempt, Delivery, Project, Run


class GitHubConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str = Field(pattern="^" + NAME + "$")
    remote: str = Field(default="origin", pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    draft_pr: bool = Field(default=True, strict=True)
    required_checks: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("repo")
    @classmethod
    def canonical(cls, value):
        if value.lower().endswith(".git") or value.split("/")[1] in (".", ".."):
            raise ValueError("Expected owner/repo without a .git suffix")
        return value

    @field_validator("required_checks")
    @classmethod
    def check_names(cls, values):
        if len(set(values)) != len(values) or any(
            not 1 <= len(name) <= 160 or name.strip() != name or not name.isprintable() for name in values
        ):
            raise ValueError("Use distinct, non-empty GitHub check names")
        return values


class Destination(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: GitHubConfig | None = None
    config: GitHubConfig | None


class SyncPull(BaseModel):
    model_config = ConfigDict(extra="forbid")
    head_sha: str = Field(pattern="^[0-9a-f]{40}$")


def reject_pull(ticket, merged_sha):
    if ticket.receipt or ticket.locked_project or ticket.external["phase"] in ("archived", "retired"):
        raise Rejected("Reconcile the pending GitHub mirror update first")
    if ticket.lease_id and ticket.lease_until > time.time():
        raise Rejected("GitHub synchronization in progress. Refresh before rejecting")
    ticket.lease_id = ticket.lease_until = None
    if ticket.external.get("state") == "merged" or merged_sha:
        if (
            not merged_sha
            or ticket.external.get("state") != "merged"
            or ticket.external.get("merged_sha") != merged_sha
        ):
            raise Rejected("Confirm the exact GitHub merge to retire this revision without acceptance")
        ticket.external = {**ticket.external, "phase": "retired"}
        ticket.next_sync_at = None
        ticket.error = None
        return
    ticket.next_sync_at = (
        ticket.external.get("retry_at", 0)
        if ticket.pull or ticket.external.get("phase") == "creating"
        else None
    )


def acknowledge_rejected_merge(db, row, ticket, payload, user):
    """The author may already have a replacement task. Only update the old PR evidence."""
    previous = row.review or {}
    if previous.get("retired_merge_sha"):
        decision = previous.get("retirement", previous)
        if (
            previous["retired_merge_sha"] == payload.merged_sha
            and decision.get("actor") == user
            and decision.get("reason") == payload.reason
        ):
            return
        raise Rejected("The GitHub merge already has a final disposition")
    if ticket.state != "rejected" or previous.get("head_sha") != row.head_sha:
        raise Rejected("GitHub rejection does not match the selected revision")
    reject_pull(ticket, payload.merged_sha)
    decision = dict(actor=user, reason=payload.reason, at=time.time())
    row.review = {**previous, "retired_merge_sha": payload.merged_sha, "retirement": decision}
    audit(db, row.project_id, "github.retired", user, row.review, row.id)


def pinned(db, project_id, attempt_id, head_sha, *, lock=False):
    row = db.get(Attempt, attempt_id)
    if not row or row.project_id != project_id or not row.run_id or row.head_sha != head_sha:
        raise Rejected("GitHub attempt or revision changed")
    run = db.get(Run, row.run_id)
    ticket = db.get(Delivery, row.id, with_for_update=lock)
    if not matches(ticket, row, run) or run.delivery != "github":
        raise Rejected("No matching GitHub delivery")
    return row, ticket


def register_github(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}", tags=["github"])

    @router.put("/github")
    def configure_github(project_id: str, payload: Destination, db=DB, user=USER):
        if not db.info.get("admin"):
            raise HTTPException(403, "Only the Factory administrator can bind the worker's GitHub account")
        project = db.get(Project, project_id, with_for_update=True)
        if not project or "://" in project.repository or project.base_branch.startswith("factory/"):
            raise Rejected("GitHub requires a local clone and a base outside the factory/ namespace")
        config = payload.config.model_dump() if payload.config else None
        previous = payload.previous.model_dump() if payload.previous else None
        if project.github_config != config:
            if project.github_config != previous:
                raise Rejected("GitHub settings changed. Refresh the project before saving")
            project.github_config = config
            audit(db, project.id, "github.configured", user, dict(before=previous, after=config))
        return {"github_config": config}

    @router.get("/attempts/{attempt_id}/github/commits")
    def github_commits(
        project_id: str, attempt_id: str, head_sha: str = Query(pattern="^[0-9a-f]{40}$"), db=DB, user=USER
    ):
        row, ticket = pinned(db, project_id, attempt_id, head_sha)
        if not ticket.external.get("commits") or ticket.state == "included":
            raise Rejected("Inspect the final GitHub revision for this plan")
        repo = mirror_path(settings, db.get(Project, project_id))
        result = history(repo, row.base_sha, head_sha)
        if len(result) != ticket.external["commits"]:
            raise Rejected("Outgoing GitHub history changed")
        return result

    @router.post("/attempts/{attempt_id}/github/sync", status_code=202)
    def sync_github(project_id: str, attempt_id: str, payload: SyncPull, db=DB, user=USER):
        db.get(Project, project_id, with_for_update=True)
        row, ticket = pinned(db, project_id, attempt_id, payload.head_sha, lock=True)
        if (
            ticket.state != row.status
            or row.status not in ("review", "rejected")
            or ticket.external.get("phase") in ("archived", "retired")
            or (row.status == "rejected" and not ticket.pull and ticket.external.get("phase") != "creating")
            or (
                ticket.external.get("phase") == "ready"
                and ticket.external.get("approval_before_push")
                and not ticket.decision
            )
        ):
            raise Rejected("No eligible GitHub delivery for this revision")
        if ticket.external.get("retry_at", 0) > time.time():
            return {"state": "deferred", "retry_at": ticket.external["retry_at"]}
        if ticket.next_sync_at != 0:
            ticket.next_sync_at = 0
            audit(
                db,
                project_id,
                "github.sync_requested",
                user,
                dict(head_sha=row.head_sha, run_id=row.run_id),
                row.id,
            )
        return {"state": "pending"}

    app.include_router(router)
