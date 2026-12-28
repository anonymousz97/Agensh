"""Only deliberately activated observations backed by accepted revisions can reach a writer."""

import hashlib
import json

from sqlalchemy import select

from . import continuations, product, repairs, staging
from .domain import Rejected, audit, get_project, get_task
from .models import PR_DELIVERIES, Attempt, Delivery, Lesson, LessonUse
from .plan_protocol import checked


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def kind(task):
    return (task.agent or {}).get("kind", "general")


def validate_merge(db, settings, row, task, run):
    from .delivery import matches
    from .github_evidence import eligible

    ticket = db.get(Delivery, row.id)
    if not matches(ticket, row, run) or ticket.state != "merged" or not ticket.pull:
        raise Rejected("Learning from PRs requires a confirmed merge")
    continuations.delivery_checks(db, settings, row, run)
    receipt = ticket.receipt or {}
    decision = ticket.decision or {}
    expected = {**decision, "pull": ticket.pull, "merge_sha": receipt.get("merge_sha")}
    if staging.integrated(run, task):
        expected["integration_id"] = row.id
    if (
        receipt.get("phase") != "merged"
        or not decision.get("id")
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
        if (
            evidence.get("merged_sha") != receipt["merge_sha"]
            or evidence.get("merged_by") != receipt.get("merged_by")
            or receipt.get("review_id") != (evidence.get("reviews") or {}).get("review_id")
            or not eligible(evidence, run, row.head_sha)
        ):
            raise Rejected("GitHub review evidence changed")
    return [receipt["review_id"], receipt.get("merged_by"), ticket.protected_paths]


def proof(db, settings, project_id, attempt_id, head_sha, check_index, observation):
    """Bind the observation to server records, never to submitted checks, logs or verdicts."""
    row = db.get(Attempt, attempt_id)
    if not row or row.project_id != project_id or row.id != attempt_id:
        raise Rejected("Unknown learning source in this project")
    task = get_task(db, project_id, row.task_id)
    review = row.review or {}
    scope = product.policy(db, row)
    if (
        row.status != "accepted"
        or task.status != "done"
        or task.accepted_attempt_id != row.id
        or not row.generation
        or row.cancel_requested
        or not row.base_sha
        or row.branch != "factory/" + row.id
        or not row.head_sha
        or row.head_sha != head_sha
        or review.get("head_sha") != head_sha
        or not review.get("actor")
        or review.get("integration_id", row.id) != row.id
        or not continuations.green(row, scope.checks)
        or not 0 <= check_index < len(row.checks)
    ):
        raise Rejected("Select a successful check on the accepted final revision")
    product.signoff(db, row, review["actor"], decision=review)
    merge = None
    if row.run_id and scope.delivery in PR_DELIVERIES:
        merge = validate_merge(db, settings, row, task, scope)
    verification = None
    if row.independent_qa or (row.flow or {}).get("kind") == "qa":
        author, developer = staging.verification_pair(
            db, task, scope if row.run_id else None, row, scope.checks
        )
        if row.run_id:
            continuations.delivery_checks(db, settings, author, scope)
        verification = [
            row.native_session,
            row.flow,
            author.id,
            author.generation,
            developer.id,
            developer.generation,
            developer.native_session,
        ]

    suite = digest(scope.checks)
    revision = digest(
        [
            project_id,
            row.run_id,
            task.id,
            task.version,
            verification,
            merge,
            task.title,
            task.criteria,
            kind(task),
            row.id,
            row.generation,
            row.request_version,
            row.base_sha,
            row.head_sha,
            suite,
            [review.get(k) for k in ("actor", "id", "product", "merge_sha", "pull")],
            [[c.get(k) for k in ("source", "image_id", "head_sha", "exit_code")] for c in row.checks],
            check_index,
            checked(observation),
        ]
    )
    return dict(kind=kind(task), suite=suite, revision=revision)


def eligible(db, settings, lesson):
    from .approval import owner

    if lesson.status == "verified" and (
        not lesson.verified_by or not owner(db, settings, lesson.project_id, lesson.verified_by)
    ):
        return False
    try:
        identity = proof(
            db,
            settings,
            lesson.project_id,
            lesson.attempt_id,
            lesson.head_sha,
            lesson.check_index,
            lesson.observation,
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        # A malformed or retired evidence record must not become prompt text.
        return False
    return all(getattr(lesson, key) == value for key, value in identity.items())


def recommend(db, settings, row, task, run):
    profile = row.agent_profile or {}
    if (
        row.runtime not in repairs.AGENTS
        or not row.agent_role
        or row.agent_role in ("planner", "reviewer", "tester")
        or profile.get("permissions") != "workspace-write"
        or profile.get("planning")
        or (row.flow or {}).get("kind") == "qa"
        or row.task_id != task.id
        or row.project_id != task.project_id
        or row.run_id != (run.id if run else None)
        or (run and run.project_id != row.project_id)
    ):
        return []
    suite = digest((run or get_project(db, row.project_id)).checks)
    candidates = db.scalars(
        select(Lesson)
        .where(
            Lesson.project_id == row.project_id,
            Lesson.kind == kind(task),
            Lesson.status == "verified",
            Lesson.verified_by.is_not(None),
            Lesson.verified_at <= row.created_at,
            Lesson.retired_at.is_(None),
            Lesson.suite == suite,
        )
        .order_by(Lesson.verified_at.desc(), Lesson.id.desc())
        .limit(3)
    )
    return [
        dict(
            id=item.id,
            revision=item.revision,
            head_sha=item.head_sha,
            check_number=item.check_index + 1,
            observation=item.observation,
        )
        for item in candidates
        if eligible(db, settings, item)
    ]


def validate_launch(db, settings, row, run, lessons):
    # These locks are held by Runner.assignment through process launch or ACP grant.
    if lessons and recommend(db, settings, row, get_task(db, row.project_id, row.task_id), run) != lessons:
        raise Rejected("Project lessons changed before launch. Retry for fresh context")


def record_use(db, row, lessons):
    for lesson in lessons:
        db.add(
            LessonUse(
                attempt_id=row.id,
                lesson_id=lesson["id"],
                generation=row.generation,
                revision=lesson["revision"],
            )
        )
    if lessons:
        audit(
            db,
            row.project_id,
            "lesson.assigned",
            "runner",
            dict(generation=row.generation, run_id=row.run_id, lesson_ids=[e["id"] for e in lessons]),
            row.id,
        )


def assigned_ids(db, row):
    if db.info.get("role") != "owner" or not row.generation or row.runtime not in repairs.AGENTS:
        return []
    return list(
        db.scalars(
            select(LessonUse.lesson_id)
            .join(Lesson)
            .where(
                LessonUse.attempt_id == row.id,
                LessonUse.generation == row.generation,
                Lesson.project_id == row.project_id,
                Lesson.revision == LessonUse.revision,
            )
            .order_by(LessonUse.lesson_id)
        )
    )
