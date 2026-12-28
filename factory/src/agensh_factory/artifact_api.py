"""Owner-only review and download of a checked delivery. No project code runs here."""

from fastapi import APIRouter, HTTPException, Response
from pydantic import Field

from . import continuations, delivery, product, staging
from . import delivery_artifact as artifact
from .activity_changes import content_patch
from .activity_io import ID
from .agents import Strict
from .domain import Rejected, audit
from .git_read import SHA
from .gitops import mirror_path, safe_check
from .models import PR_DELIVERIES, Attempt, Delivery, Project, Run, Task


class Download(Strict):
    base_sha: str = Field(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")
    head_sha: str = Field(pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def scoped(db, settings, project_id, attempt_id, base, head, *, lock):
    if db.info.get("role") != "owner":
        raise HTTPException(403, "Project ownership required")
    project = db.get(Project, project_id, with_for_update=lock)
    row = db.get(Attempt, attempt_id, with_for_update=lock)
    if (
        not project
        or project.id != project_id
        or not row
        or row.project_id != project_id
        or row.id != attempt_id
    ):
        raise HTTPException(404, "Unknown delivery")
    task = db.get(Task, row.task_id)
    run = db.get(Run, row.run_id) if row.run_id else None
    accepted = row.status == "accepted"
    decision = row.review or {}
    if (
        row.status not in ("review", "accepted")
        or row.cancel_requested
        or (row.base_sha, row.head_sha) != (base, head)
        or not SHA.fullmatch(base)
        or not SHA.fullmatch(head)
        or not ID.fullmatch(project_id)
        or not ID.fullmatch(attempt_id)
        or not row.generation
        or not isinstance(decision, dict)
        or row.branch != "factory/" + row.id
        or not task
        or task.project_id != project_id
        or task.id != row.task_id
        or (row.run_id and (not run or run.project_id != project_id or run.id != row.run_id))
        or (project.require_pr and not (run and run.delivery in PR_DELIVERIES))
        or (not accepted and task.status != "review")
        or (
            accepted
            and (
                task.status != "done"
                or task.accepted_attempt_id != row.id
                or not decision.get("actor")
                or decision.get("base_sha", base) != base
                or decision.get("head_sha") != head
                or decision.get("generation", row.generation) != row.generation
                or decision.get("integration_id", row.id) != row.id
            )
        )
    ):
        raise Rejected("This delivery is no longer available at the selected revisions")
    # Direct policy may have changed after acceptance. Preserve that attempt's exact historical receipts.
    if not isinstance(row.checks, list) or not all(isinstance(c, dict) for c in row.checks):
        raise Rejected("Incomplete delivery checks")
    try:
        receipts = [safe_check(c.get("command")) for c in row.checks]
    except ValueError:
        raise Rejected("Invalid delivery checks") from None
    commands = receipts if accepted and not run else (run or project).checks
    if not continuations.green(row, commands):
        raise Rejected("Delivery checks do not match the candidate")
    flow = row.flow or {}
    if not isinstance(flow, dict):
        raise Rejected("Invalid delivery evidence")
    if (
        row.independent_qa
        or flow.get("kind") == "qa"
        or (run and run.workflow not in ("manual", "adaptive") and row.runtime != "sync")
    ):
        # The Tester has its own checks. The original candidate must still have both CI receipts too.
        try:
            if not ID.fullmatch(flow.get("source_id", "")):
                raise Rejected("Invalid verification source")
            author, _ = staging.verification_pair(db, task, run, row, commands)
            continuations.delivery_checks(db, settings, author, run)
        except (AttributeError, KeyError, TypeError):
            raise Rejected("Invalid independent verification evidence") from None
    ticket = db.get(Delivery, row.id)
    if run and run.delivery in PR_DELIVERIES:
        if accepted:
            delivery.validate_merge(db, settings, row, task, run)
        else:
            continuations.delivery_checks(db, settings, row, run)
            if ticket.state != "review":
                raise Rejected("Pull request evidence no longer matches the delivery")
    elif ticket:
        raise Rejected("Unexpected pull request evidence")
    summary = product.historical(db, row, run or project, commands) if accepted else None
    return project, row, summary


def verify(repo, project, row):
    if repo.resolve(strict=True) != repo or (repo / "objects").resolve(strict=True) != repo / "objects":
        raise Rejected("Delivery mirror unavailable")

    def ref(name):
        return (
            artifact.git_bytes(
                repo, "rev-parse", "--verify", "--end-of-options", "refs/heads/" + name, limit=100
            )
            .decode()
            .strip()
        )

    current = ref(project.base_branch)
    if row.status == "review":
        if current != row.base_sha or ref(row.branch) != row.head_sha:
            raise Rejected("Review revisions changed. Recheck the current branch")
        if row.independent_qa and ref("factory/" + row.flow["source_id"]) != row.head_sha:
            raise Rejected("The original candidate no longer matches the verified revision")
    else:
        # Accepted history survives later integrations, but never a rewrite dropping this candidate.
        artifact.git_bytes(repo, "merge-base", "--is-ancestor", row.head_sha, current, limit=100)
    artifact.git_bytes(repo, "merge-base", "--is-ancestor", row.base_sha, row.head_sha, limit=100)


def build(settings, project, row, summary, *, file_id=None):
    repo = mirror_path(settings, project)
    try:
        verify(repo, project, row)
        files, excluded = artifact.inspect(repo, row, secrets=(settings.signing_key, settings.password_hash))
        if file_id is not None:
            if file_id not in files:
                raise HTTPException(404, "Unknown delivery file")
            item, before, after = files[file_id]
            # Even a literal Git pathspec for "a" can include "a/.env" when a directory
            # becomes a file. Compare only the already inspected blobs for this entry.
            return dict(
                file=item,
                base_sha=row.base_sha,
                head_sha=row.head_sha,
                text=(before if after is None else after).decode(),
                **content_patch(before, after),
            )
        manifest = dict(
            version=1,
            project_id=project.id,
            task_id=row.task_id,
            attempt_id=row.id,
            run_id=row.run_id,
            generation=row.generation,
            status=row.status,
            checks_passed=len(row.checks),
            product=summary,
            base_sha=row.base_sha,
            head_sha=row.head_sha,
            files=[item for item, _, _ in files.values()],
            excluded=excluded,
        )
        if not files or excluded:
            return {**manifest, "download": None}, None
        changes = artifact.patch(repo, row)
        if not changes:
            raise Rejected("No patch available for this delivery")
        bundle = artifact.archive(manifest, changes)
        manifest["download"] = dict(
            filename=f"factory-{row.id[:12]}-{row.head_sha[:12]}.zip",
            size=len(bundle),
            sha256=artifact.digest(bundle),
        )
        return manifest, bundle
    except Rejected:
        raise
    except (OSError, RuntimeError, ValueError):
        raise Rejected("Cannot verify the pinned delivery within the Git read limits") from None


def register_artifacts(app, DB, USER, settings):
    router = APIRouter(prefix="/api/projects/{project_id}/attempts/{attempt_id}/artifact", tags=["delivery"])

    @router.get("")
    def delivery_manifest(project_id: str, attempt_id: str, base_sha: str, head_sha: str, db=DB, user=USER):
        scope = scoped(db, settings, project_id, attempt_id, base_sha, head_sha, lock=False)
        report, _ = build(settings, *scope)
        return report

    @router.get("/files/{file_id}")
    def delivery_preview(
        project_id: str, attempt_id: str, file_id: str, base_sha: str, head_sha: str, db=DB, user=USER
    ):
        scope = scoped(db, settings, project_id, attempt_id, base_sha, head_sha, lock=False)
        return build(settings, *scope, file_id=file_id)

    @router.post("/download")
    def download_delivery(project_id: str, attempt_id: str, payload: Download, db=DB, user=USER):
        project, row, summary = scoped(
            db, settings, project_id, attempt_id, payload.base_sha, payload.head_sha, lock=True
        )
        report, bundle = build(settings, project, row, summary)
        metadata = report["download"]
        if not bundle or metadata["sha256"] != payload.sha256:
            raise Rejected("Archive unavailable or changed. Refresh the delivery manifest")
        audit(
            db,
            project_id,
            "delivery.artifact_exported",
            user,
            dict(
                task_id=row.task_id,
                run_id=row.run_id,
                base_sha=row.base_sha,
                head_sha=row.head_sha,
                status=row.status,
                sha256=metadata["sha256"],
                size=metadata["size"],
                files=len(report["files"]),
            ),
            row.id,
        )
        return Response(
            bundle,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{metadata["filename"]}"',
                "Content-Security-Policy": "sandbox; default-src 'none'",
                "X-Artifact-SHA256": metadata["sha256"],
            },
        )

    app.include_router(router)
