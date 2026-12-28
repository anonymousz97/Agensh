"""Operator observations per acceptance criterion, separate from runner checks and approvals."""

import hashlib
import json
import re
from typing import Literal

from pydantic import Field, field_validator, model_validator
from sqlalchemy import select

from . import continuations, staging
from .agents import Strict
from .domain import Rejected, audit, get_project, get_task
from .models import PR_DELIVERIES, Delivery, ProductReview, Run, Task
from .plan_protocol import checked


class Finding(Strict):
    id: str = Field(pattern=r"^[0-9a-f]{32}:[1-9][0-9]{0,4}$")
    status: Literal["pending", "pass", "fail", "blocked"]
    note: str = Field(default="", max_length=500)
    check_index: int | None = Field(None, ge=0, lt=20, strict=True)

    @field_validator("note")
    @classmethod
    def evidence(cls, value):
        return checked(value.strip())

    @model_validator(mode="after")
    def valid_evidence(self):
        if self.status == "pending":
            if self.note or self.check_index is not None:
                raise ValueError("Choose an assessment before recording evidence")
        elif len(self.note) < 5:
            raise ValueError("Describe what you verified for this criterion")
        return self


class Assessment(Strict):
    head_sha: str = Field(pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    version: int = Field(ge=0, strict=True)
    entries: list[Finding] = Field(min_length=1, max_length=16000)


def policy(db, row):
    """Direct work uses the locked project policy. Runs keep the policy at creation."""
    if row.run_id:
        run = db.get(Run, row.run_id)
        if not run or run.project_id != row.project_id:
            raise Rejected("Product review run differs from the assignment")
        return run
    return get_project(db, row.project_id)


def criteria(db, row, scope):
    task = get_task(db, row.project_id, row.task_id)
    tasks = [task]
    if row.run_id and staging.integrated(scope, task):
        tasks = list(
            db.scalars(
                select(Task)
                .where(Task.project_id == row.project_id, Task.plan_id == task.plan_id, Task.plan_step > 0)
                .order_by(Task.plan_step)
            )
        )
        if not tasks or len(tasks) > 21 or tasks[-1].id != task.id:
            raise Rejected("Product sign-off requires the final integrated revision")
    items = []
    for item in tasks:
        lines = [line.strip() for line in item.criteria.splitlines() if line.strip()]
        if not lines:
            raise Rejected("Acceptance criteria required")
        for n, line in enumerate(lines, 1):
            text = re.sub(r"^(?:[-*•]|\d+[.)])\s+(?:\[[ xX]\]\s+)?", "", line)
            items.append(dict(id=f"{item.id}:{n}", step=item.plan_step, title=item.title, text=text or line))
    # Do not bind mutable status (review -> accepting -> accepted), log retention or time.
    contents = [
        row.project_id,
        row.run_id,
        row.task_id,
        row.id,
        row.generation,
        row.base_sha,
        row.head_sha,
        row.request_version,
        task.plan_id,
        [[c.get(k) for k in ("command", "head_sha", "exit_code", "source", "image_id")] for c in row.checks],
        [(t.id, t.title, t.criteria, t.plan_step) for t in tasks],
    ]
    revision = hashlib.sha256(json.dumps(contents, separators=(",", ":")).encode()).hexdigest()
    return items, revision


def latest(db, row):
    return db.scalar(
        select(ProductReview)
        .where(ProductReview.attempt_id == row.id)
        .order_by(ProductReview.version.desc())
        .limit(1)
    )


def valid_report(report, revision, items, row):
    if report.revision != revision or not isinstance(report.entries, list):
        return False
    try:
        entries = [Finding.model_validate(value) for value in report.entries]
    except ValueError:
        return False
    return [entry.id for entry in entries] == [item["id"] for item in items] and all(
        entry.check_index is None or entry.check_index < len(row.checks) for entry in entries
    )


def editable(db, row, scope, user):
    if db.info.get("role") != "owner" or row.status != "review" or row.cancel_requested:
        return False
    task = get_task(db, row.project_id, row.task_id)
    if task.status != "review" or not row.base_sha or not row.head_sha or not row.generation:
        return False
    if row.run_id and scope.delivery in PR_DELIVERIES:
        from .approval import independent, reviewable
        from .delivery import matches

        ticket = db.get(Delivery, row.id)
        return bool(
            matches(ticket, row, scope)
            and ticket.state == "review"
            and not ticket.decision
            and not ticket.receipt
            and (ticket.external or {}).get("state") != "closed"
            and independent(db, row, user)
            and reviewable(scope)
        )
    return True


def view(db, row, user):
    if row.status not in ("review", "accepting", "accepted", "rejected"):
        return None
    if row.status == "accepted" and (row.review or {}).get("integration_id", row.id) != row.id:
        return None  # Staged steps carry the final review and its integration_id.
    scope = policy(db, row)
    report = latest(db, row)
    if not report and (not scope.require_product_acceptance or row.status not in ("review", "accepting")):
        return None
    items, revision = criteria(db, row, scope)
    stale = bool(report and not valid_report(report, revision, items, row))
    saved = {e["id"]: e for e in report.entries} if report and not stale else {}
    private = db.info.get("role") == "owner"
    for item in items:
        value = saved.get(item["id"], {})
        item.update(status=value.get("status", "pending"), check_index=value.get("check_index"))
        if private:
            item["note"] = value.get("note", "")
    passed = sum(item["status"] == "pass" for item in items)
    # Direct projects can change commands after delivery. Keep the historical evidence pinned.
    commands = (
        [c.get("command") for c in row.checks] if row.status in ("accepted", "rejected") else scope.checks
    )
    checks_ok = continuations.green(row, commands)
    return dict(
        revision=revision,
        version=report.version if report else 0,
        head_sha=row.head_sha,
        actor=report.actor if report else None,
        recorded_at=report.created_at if report else None,
        editable=editable(db, row, scope, user),
        stale=stale,
        checks_ok=checks_ok,
        criteria=items,
        passed=passed,
        ready=bool(
            report and passed == len(items) and checks_ok and (report.actor == user or row.status != "review")
        ),
    )


def record(db, row, user, payload):
    scope = policy(db, row)
    if not scope.require_product_acceptance or not editable(db, row, scope, user):
        raise Rejected("This revision is not available for product assessment")
    items, revision = criteria(db, row, scope)
    if (
        row.head_sha != payload.head_sha
        or revision != payload.revision
        or [e.id for e in payload.entries] != [i["id"] for i in items]
        or not continuations.green(row, scope.checks)
        or any(e.check_index is not None and e.check_index >= len(row.checks) for e in payload.entries)
    ):
        raise Rejected("Review all current criteria and check references on the selected revision")
    entries = [e.model_dump() for e in payload.entries]
    if len(json.dumps(entries)) > 8 * 1024**2:
        raise Rejected("Shorten your product assessment")
    report = latest(db, row)
    version = report.version if report else 0
    if version != payload.version:
        if (
            report
            and report.actor == user
            and report.revision == revision
            and version == payload.version + 1
            and report.entries == entries
        ):
            return view(db, row, user)
        raise Rejected("Product evidence changed. Refresh before saving")
    updated = ProductReview(
        attempt_id=row.id, version=version + 1, revision=revision, actor=user, entries=entries
    )
    db.add(updated)
    audit(
        db,
        row.project_id,
        "product.evaluated",
        user,
        dict(
            run_id=row.run_id,
            head_sha=row.head_sha,
            revision=revision,
            version=updated.version,
            total=len(items),
            passed=sum(e.status == "pass" for e in payload.entries),
        ),
        row.id,
    )
    db.flush()
    return view(db, row, user)


def signoff(db, row, actor, *, expected=None, decision=None):
    """Rebuild the matrix under the project lock before approval and integration."""
    scope = policy(db, row)
    if not scope.require_product_acceptance:
        if expected is not None or (decision or {}).get("product"):
            raise Rejected("Product policy differs from the reviewed assignment")
        return {}
    return _evidence(db, row, scope, scope.checks, actor, expected, decision)


def historical(db, row, scope, commands):
    """Validate the saved assessment without retroactively applying new direct-project settings."""
    decision = row.review
    if row.status != "accepted" or not isinstance(decision, dict) or not decision.get("actor"):
        raise Rejected("Missing final review")
    if not decision.get("product") and not (row.run_id and scope.require_product_acceptance):
        if latest(db, row):
            raise Rejected("Missing product receipt")
        return None
    receipt = _evidence(db, row, scope, commands, decision["actor"], None, decision)["product"]
    return {"version": receipt["version"], "passed": receipt["passed"]}


def _evidence(db, row, scope, commands, actor, expected, decision):
    report = latest(db, row)
    prior = (decision or {}).get("product")
    if prior is not None and not isinstance(prior, dict):
        raise Rejected("Invalid product receipt")
    if not report or report.actor != actor or report.version != (prior.get("version") if prior else expected):
        raise Rejected("Record each criterion as the approving owner before acceptance")
    items, revision = criteria(db, row, scope)
    if (
        not valid_report(report, revision, items, row)
        or not continuations.green(row, commands)
        or any(e.get("status") != "pass" for e in report.entries)
    ):
        raise Rejected("Product criteria are incomplete or no longer match this revision")
    receipt = dict(
        version=report.version,
        revision=revision,
        passed=len(items),
        attempt_id=row.id,
        head_sha=row.head_sha,
        evidence_digest=hashlib.sha256(json.dumps(report.entries, sort_keys=True).encode()).hexdigest(),
    )
    if decision is not None and prior != receipt:
        raise Rejected("The product assessment has changed since approval")
    return dict(product=receipt)
