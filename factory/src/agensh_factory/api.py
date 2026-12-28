"""Operator HTTP boundary. Long-running attempts are consumed by the separate runner."""

import os
import shutil
import time
from contextlib import asynccontextmanager
from importlib.metadata import version as package_version
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError

from . import approval, claims, learning, maintenance, product
from .attempt_pages import attempt_page
from .auth import COOKIE, MAX_AGE, Auth
from .config import Settings
from .db import connect, ready
from .domain import (
    ClaimCollision,
    Rejected,
    audit,
    control,
    dependencies,
    edit_task,
    enqueue,
    get_project,
    get_task,
    worker_harness,
)
from .gitops import (
    GitError,
    create_mirror,
    integrate,
    mirror_path,
    safe_check,
)
from .model_registry import validate_choices
from .models import Attempt, Delivery, Event, Membership, Project, Run, Task, present
from .permissions import authorize, checks_revision, project_view, register_permissions, visible_projects
from .readiness import register_readiness
from .schemas import (
    ControlInput,
    Dispatch,
    Login,
    ProjectChecks,
    ProjectInput,
    Rejection,
    Review,
    TaskEdit,
    TaskInput,
)
from .sources import prepare_repository, registry, source_head
from .usage_queries import InFlightReports


def create_app(settings: Settings | None = None):
    settings = settings or Settings.load()
    engine, sessions = connect(settings.database_url)
    auth = Auth(settings)
    reports = InFlightReports()

    @asynccontextmanager
    async def lifespan(app):
        with maintenance.access(settings):
            try:
                yield
            finally:
                engine.dispose()

    app = FastAPI(title="SWE-Agent-Factory", version=package_version("agensh-factory"), lifespan=lifespan)
    app.state.sessions, app.state.settings = sessions, settings

    @app.middleware("http")
    async def request_boundary(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if request.headers.get("x-factory-request") != "1" or (
                origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}"
            ):
                return JSONResponse({"detail": "Same-origin request required"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_, error):
        # Pydantic's default response echoes input, including passwords.
        errors = [{"loc": item["loc"], "msg": item["msg"], "type": item["type"]} for item in error.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.exception_handler(SQLAlchemyError)
    async def storage_error(_, error):
        return JSONResponse(
            {"detail": "Database unavailable. Check status before retrying a command"}, status_code=503
        )

    @app.exception_handler(Rejected)
    async def domain_error(_, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(GitError)
    async def git_error(_, error):
        return JSONResponse({"detail": str(error)}, status_code=422)

    def database(request: Request):
        with sessions() as db, db.begin():
            if engine.dialect.name == "sqlite" and request.method not in ("GET", "HEAD"):
                db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            yield db

    # Never acknowledge a queued command, review or login before the DB commit.
    DB = Depends(database, scope="function")

    def authenticated(request: Request, db=DB):
        user = authorize(db, request, settings, auth.require(db, request))
        if request.method not in ("GET", "HEAD"):
            maintenance.writable(db)
        return user

    USER = Depends(authenticated)
    from . import continuations, staging, verification
    from .agent_api import register_agents
    from .artifact_api import register_artifacts
    from .autonomy import register_autonomy
    from .budget_api import register_budget_routes
    from .capacity import register_capacity
    from .checkpoint_api import checkpoint_view, register_checkpoints
    from .conflict_api import register_conflicts
    from .evidence import register_evidence
    from .git_inventory import register_git
    from .github_api import register_github
    from .history import register_history_routes
    from .lesson_api import register_lessons
    from .plan_api import register_plans
    from .progress import register_progress
    from .routing_api import register_routing
    from .run_api import register_run_routes
    from .session_queries import register_sessions
    from .source_sync import register_source_routes
    from .task_logs import register_task_logs

    register_agents(app, DB, USER, settings)
    register_routing(app, DB, USER, settings)
    register_artifacts(app, DB, USER, settings)
    register_autonomy(app, DB, USER)
    register_budget_routes(app, DB, USER, settings)
    register_capacity(app, DB, USER, settings)
    register_checkpoints(app, DB, USER, settings)
    register_sessions(app, DB, USER, settings)
    register_history_routes(app, DB, USER, settings)
    register_lessons(app, DB, USER, settings)
    register_git(app, DB, USER, settings)
    register_github(app, DB, USER, settings)
    register_evidence(app, DB, USER)
    register_conflicts(app, DB, USER, settings)
    claims.register_claims(app, DB, USER, settings)
    register_plans(app, DB, USER, settings)
    register_progress(app, DB, USER, settings)
    register_run_routes(app, DB, USER, settings)
    register_source_routes(app, DB, USER, settings)
    register_readiness(app, DB, USER, settings)
    register_task_logs(app, DB, USER, settings)
    register_permissions(app, DB, USER, settings)

    @app.get("/healthz")
    def health():
        return {"ok": True, "service": "factory-api"}

    @app.get("/readyz")
    def readiness(response: Response):
        try:
            ok = ready(engine)
        except Exception:
            ok = False
        response.status_code = 200 if ok else 503
        return {"ready": ok}

    @app.post("/api/login")
    def login(payload: Login, request: Request, response: Response, db=DB):
        token = auth.login(db, request, payload)
        response.set_cookie(
            COOKIE, token, max_age=MAX_AGE, httponly=True, secure=settings.secure_cookie, samesite="strict"
        )
        return {
            "username": payload.username,
            "role": "owner" if payload.username == settings.username else "member",
        }

    @app.post("/api/logout")
    def logout(request: Request, response: Response, db=DB):
        auth.logout(db, request)
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/me")
    def me(db=DB, user=USER):
        return {"username": user, "role": db.info["role"], "mode": "local-trusted-repository"}

    @app.get("/api/system")
    def system(db=DB, user=USER):
        row = control(db)
        fresh, codex, version = worker_harness(db)
        unknown = select(func.count()).select_from(Attempt).where(Attempt.status == "unknown")
        if user != settings.username:
            unknown = unknown.where(
                Attempt.project_id.in_(select(Membership.project_id).where(Membership.username == user))
            )
        return {
            **present(db, row),
            "runner_online": fresh,
            "max_workers": settings.max_workers,
            "unknown_attempts": db.scalar(unknown),
            "codex_available": codex,
            "codex_version": version,
            "repository_root": str(settings.repository_root) if user == settings.username else None,
            "budget_mode": "soft",
            "mode": "local-trusted-repository",
            "observed_at": time.time(),
        }

    @app.put("/api/system")
    def set_control(payload: ControlInput, db=DB, user=USER):
        row = control(db)
        row.paused, row.token_limit = payload.paused, payload.token_limit
        for project_id in db.scalars(select(Project.id)):
            audit(db, project_id, "factory.control", user, payload.model_dump())
        return present(db, row)

    @app.get("/api/projects")
    def projects(db=DB, user=USER):
        return visible_projects(db, user, settings)

    @app.get("/api/repositories")
    def registered_repositories(user=USER):
        return [{"alias": alias, "url": url} for url, (alias, _) in registry(settings).items()]

    @app.post("/api/projects", status_code=201)
    def add_project(payload: ProjectInput, db=DB, user=USER):
        for check in payload.checks:
            safe_check(check)
        repository = prepare_repository(settings, payload.repository, payload.base_branch)
        project = Project(**{**payload.model_dump(), "repository": repository})
        db.add(project)
        db.flush()
        try:
            create_mirror(settings, project)
        except Exception:
            shutil.rmtree(mirror_path(settings, project).parent, ignore_errors=True)
            raise
        audit(
            db,
            project.id,
            "project.created",
            user,
            {"name": project.name, "affected_ci": project.affected_ci},
        )
        return project_view(project, db.info["role"])

    @app.get("/api/projects/{project_id}/tasks")
    def tasks(project_id: str, offset: int = 0, db=DB, user=USER):
        get_project(db, project_id)
        return [
            present(db, row)
            for row in db.scalars(
                select(Task)
                .where(Task.project_id == project_id)
                .order_by(Task.created_at.desc())
                .offset(max(0, offset))
                .limit(100)
            )
        ]

    @app.get("/api/projects/{project_id}/workspace")
    def workspace_advice(project_id: str, db=DB, user=USER):
        from . import preparation

        project = get_project(db, project_id)
        info = preparation.timings(db, project_id)
        info["setup_count"] = len(project.setup or [])
        if db.info["role"] == "owner":
            info["suggestions"] = preparation.suggestions(settings, project)
        return info

    @app.put("/api/projects/{project_id}/checks")
    def project_checks(project_id: str, payload: ProjectChecks, db=DB, user=USER):
        project = db.execute(
            select(Project).where(Project.id == project_id).with_for_update()
        ).scalar_one_or_none()
        if project is None or project.id != project_id:
            raise Rejected("Project not found")
        if payload.previous_revision and payload.previous_revision != checks_revision(project):
            raise Rejected("Project checks or acceptance policy changed. Reopen settings before saving")
        if db.scalar(
            select(Attempt.id)
            .where(
                Attempt.project_id == project_id,
                Attempt.status.in_(["queued", "running", "review", "accepting", "unknown"]),
            )
            .limit(1)
        ):
            raise Rejected("Finish or resolve active attempts before changing acceptance policy")
        project.checks = payload.checks
        if "affected_ci" in payload.model_fields_set and project.affected_ci != payload.affected_ci:
            project.affected_ci = payload.affected_ci
            audit(db, project_id, "project.affected_ci_updated", user, {"enabled": project.affected_ci})
        if (
            payload.require_product_acceptance is not None
            and project.require_product_acceptance != payload.require_product_acceptance
        ):
            project.require_product_acceptance = payload.require_product_acceptance
            audit(
                db,
                project_id,
                "project.product_policy",
                user,
                {"required": project.require_product_acceptance},
            )
        if "setup" in payload.model_fields_set:
            project.setup = payload.setup or None
            audit(db, project_id, "project.setup_updated", user, {"count": len(project.setup or [])})
        audit(db, project_id, "project.checks_updated", user, {"count": len(payload.checks)})
        return project_view(project, db.info["role"])

    @app.post("/api/projects/{project_id}/tasks", status_code=201)
    def add_task(project_id: str, payload: TaskInput, db=DB, user=USER):
        get_project(db, project_id)
        validate_choices(db, payload.agent)
        values = payload.model_dump()
        values["dependencies"] = dependencies(db, project_id, payload.dependencies)
        task = Task(project_id=project_id, **values)
        db.add(task)
        db.flush()
        audit(db, project_id, "task.created", user, {"task_id": task.id, "title": task.title})
        return present(db, task)

    @app.put("/api/projects/{project_id}/tasks/{task_id}")
    def update_task(project_id: str, task_id: str, payload: TaskEdit, db=DB, user=USER):
        validate_choices(db, payload.agent)
        values = payload.model_dump(exclude={"version"})
        if "agent" not in payload.model_fields_set:
            values.pop("agent")
        edit_task(db, project_id, task_id, payload.version, values, user)
        db.expire_all()
        return present(db, get_task(db, project_id, task_id))

    @app.post("/api/projects/{project_id}/tasks/{task_id}/dispatch", status_code=202)
    def dispatch(project_id: str, task_id: str, payload: Dispatch, db=DB, user=USER):
        get_project(db, project_id)
        try:
            row = enqueue(
                db,
                project_id,
                task_id,
                payload.version,
                payload.runtime,
                payload.idempotency_key,
                user,
                payload.run_id,
                payload.agent_revision,
                independent_qa=payload.independent_qa,
                expected_base_sha=payload.expected_base_sha,
                settings=settings,
            )
        except ClaimCollision as error:
            return claims.reject(db, error.attempt, payload, user)
        return present(db, row)

    @app.get("/api/projects/{project_id}/attempts")
    def attempts(project_id: str, run_id: str | None = None, db=DB, user=USER):
        get_project(db, project_id)
        if run_id:
            from .runs import scoped_run

            scoped_run(db, project_id, run_id)
        return [
            present(db, row)
            for row in db.scalars(
                select(Attempt)
                .where(Attempt.project_id == project_id, *([Attempt.run_id == run_id] if run_id else []))
                .order_by(Attempt.created_at.desc())
                .limit(100)
            )
        ]

    @app.get("/api/projects/{project_id}/attempts/page")
    def paginated_attempts(
        project_id: str,
        run_id: str | None = Query(default=None, min_length=1, max_length=32),
        limit: int = Query(default=50, ge=1, le=100),
        cursor: str | None = Query(default=None, min_length=1, max_length=1024),
        with_task_title: bool = False,
        db=DB,
        user=USER,
    ):
        """Read older history; refresh without a cursor to see newer inserts."""
        return attempt_page(
            db, settings.signing_key, project_id, run_id, limit, cursor, with_task_title=with_task_title
        )

    def attempt_for(db, project_id, attempt_id):
        row = db.get(Attempt, attempt_id)
        if row is None or row.project_id != project_id:
            raise Rejected("Attempt not found in project")
        return row

    @app.get("/api/projects/{project_id}/attempts/{attempt_id}")
    def attempt_detail(project_id: str, attempt_id: str, db=DB, user=USER):
        from . import affected_ci
        from .leases import command_status
        from .repairs import FINISHED_VERSION_DELTA, is_check_question

        result = db.execute(
            select(
                Attempt,
                Task.title,
                Task.status,
                Task.accepted_attempt_id,
                Run.name,
                Task.plan_id,
                Task.version,
                Run.workflow,
            )
            .outerjoin_from(
                Attempt, Task, (Task.id == Attempt.task_id) & (Task.project_id == Attempt.project_id)
            )
            .outerjoin_from(Attempt, Run, (Run.id == Attempt.run_id) & (Run.project_id == Attempt.project_id))
            .where(Attempt.id == attempt_id, Attempt.project_id == project_id)
        ).one_or_none()
        if result is None or result[0].project_id != project_id:
            raise Rejected("Attempt not found in project")
        row, task_title, task_status, accepted_id, run_name, plan_id, version, workflow = result
        waiting = (
            row.status == task_status == "question"
            and row.request_version is not None
            and version == row.request_version + FINISHED_VERSION_DELTA
        )
        repair_waiting = waiting and is_check_question(get_task(db, project_id, row.task_id), row)
        return {
            **present(db, row),
            "task_title": task_title,
            "plan_id": plan_id,
            "run_name": run_name,
            "can_revise": continuations.can_revise(row),
            **verification.retry_options(db, row, version),
            "integrated_review": bool(
                plan_id and workflow in ("integrated", "parallel") and row.status == "review"
            ),
            "question_waiting": waiting and not plan_id and not repair_waiting,
            "repair_waiting": repair_waiting,
            "task_accepted": row.status == "accepted" and task_status == "done" and accepted_id == row.id,
            "command": command_status(db, row),
            "affected_ci": affected_ci.view(row),
            "checkpoint": checkpoint_view(db, settings, row, user),
            "delivery": approval.view(db, row, user),
            "product_acceptance": product.view(db, row, user),
            "lesson_ids": learning.assigned_ids(db, row),
        }

    @app.put("/api/projects/{project_id}/attempts/{attempt_id}/product-acceptance")
    def assess_product(project_id: str, attempt_id: str, payload: product.Assessment, db=DB, user=USER):
        db.get(Project, project_id, with_for_update=True)
        return product.record(db, attempt_for(db, project_id, attempt_id), user, payload)

    @app.post("/api/projects/{project_id}/attempts/{attempt_id}/cancel")
    def cancel(project_id: str, attempt_id: str, db=DB, user=USER):
        from . import repairs

        db.get(Project, project_id, with_for_update=True)
        row = db.scalar(
            select(Attempt)
            .where(Attempt.project_id == project_id, Attempt.id == attempt_id)
            .with_for_update()
        )
        if not row or row.project_id != project_id:
            raise Rejected("Attempt not found in project")
        if row.cancel_requested or row.status == "cancelled":
            return {"status": "cancelled" if row.status == "cancelled" else "requested"}
        if row.status == "question":
            from . import questions

            task = get_task(db, project_id, row.task_id)
            if repairs.is_check_question(task, row):
                repairs.retire(db, task, row, user, "operator")
            else:
                questions.close(db, row, task, user)
            return {"status": "cancelled"}
        if row.status not in ("queued", "running"):
            raise Rejected("Only queued/running attempts can be cancelled; unknown attempts require recovery")
        row.cancel_requested = True
        audit(
            db,
            project_id,
            "attempt.cancel_requested",
            user,
            {"command_id": row.id, "run_id": row.run_id},
            attempt_id,
        )
        return {"status": "requested"}

    @app.post("/api/projects/{project_id}/attempts/{attempt_id}/accept")
    def accept(project_id: str, attempt_id: str, payload: Review, response: Response, db=DB, user=USER):
        get_project(db, project_id)
        project = db.execute(select(Project).where(Project.id == project_id).with_for_update()).scalar_one()
        row = attempt_for(db, project_id, attempt_id)
        if project.require_pr or (row.run_id and db.get(Run, row.run_id).delivery != "local"):
            response.status_code = 202
            return approval.request(db, settings, row, payload, user)
        approval.ensure_unlocked(db, project.id)
        if row.status != "review" or row.head_sha != payload.head_sha:
            raise Rejected("Attempt is not reviewable at this revision")
        if row.runtime == "sync":
            if source_head(settings, project) != row.source_sha:
                raise Rejected("Source branch changed. Reject this revision and request a fresh sync")
        run = db.get(Run, row.run_id) if row.run_id else None
        commands = run.checks if run else project.checks
        if not continuations.green(row, commands):
            raise Rejected("All acceptance checks must pass on the reviewed revision")
        task = get_task(db, project_id, row.task_id)
        if task.status != "review":
            raise Rejected("Task is not awaiting review")
        integration = staging.review(db, settings, project, run, task, row)
        receipt = product.signoff(db, row, user, expected=payload.product_version)
        changed = db.execute(
            update(Attempt)
            .where(Attempt.id == attempt_id, Attempt.status == "review")
            .values(status="accepting")
            .execution_options(synchronize_session=False)
        )
        if changed.rowcount != 1:
            raise Rejected("Another review decision already claimed this attempt")
        integrate(settings, project, row)
        row.review = {
            **receipt,
            "actor": user,
            "reason": payload.reason,
            "base_sha": row.base_sha,
            "head_sha": payload.head_sha,
            "generation": row.generation,
            "independent_qa": row.independent_qa,
            "at": time.time(),
        }
        row.status, task.status = "accepted", "done"
        task.accepted_attempt_id = row.id
        task.version += 1
        task.updated_at = time.time()
        staging.accept(db, integration, row)
        audit(db, project_id, "delivery.accepted", user, row.review, attempt_id)
        return present(db, row)

    @app.post("/api/projects/{project_id}/attempts/{attempt_id}/withdraw", status_code=202)
    def withdraw(project_id: str, attempt_id: str, payload: Review, db=DB, user=USER):
        db.get(Project, project_id, with_for_update=True)
        return approval.withdraw(db, attempt_for(db, project_id, attempt_id), payload, user)

    @app.post("/api/projects/{project_id}/attempts/{attempt_id}/reject")
    def reject(project_id: str, attempt_id: str, payload: Rejection, db=DB, user=USER):
        get_project(db, project_id)
        db.execute(select(Project).where(Project.id == project_id).with_for_update()).scalar_one()
        row = attempt_for(db, project_id, attempt_id)
        if payload.merged_sha:
            from .github_api import acknowledge_rejected_merge, pinned

            if payload.revision:
                raise Rejected("A merged GitHub PR cannot be revised")
            _, ticket = pinned(db, project_id, attempt_id, payload.head_sha, lock=True)
            if row.status == "rejected":
                acknowledge_rejected_merge(db, row, ticket, payload, user)
                return present(db, row)
        if payload.revision and (previous := continuations.replay(db, row, user, payload)):
            return present(db, previous)
        if row.status != "review" or row.head_sha != payload.head_sha:
            raise Rejected("Attempt is not reviewable at this revision")
        changed = db.execute(
            update(Attempt)
            .where(Attempt.id == attempt_id, Attempt.status == "review")
            .values(status="rejected")
            .execution_options(synchronize_session=False)
        )
        if changed.rowcount != 1:
            raise Rejected("Another review decision already claimed this attempt")
        row.status = "rejected"
        delivery = db.get(Delivery, row.id, with_for_update=True)
        if delivery:
            if delivery.external:
                from .github_api import reject_pull

                reject_pull(delivery, payload.merged_sha)
            delivery.state = "rejected"
        row.review = {
            "actor": user,
            "reason": payload.reason,
            "head_sha": payload.head_sha,
            "at": time.time(),
        }
        task = get_task(db, project_id, row.task_id)
        if payload.merged_sha:
            if task.status != "review" or task.accepted_attempt_id:
                raise Rejected("Task no longer awaits this GitHub revision")
            row.review = {**row.review, "retired_merge_sha": payload.merged_sha, "pull": delivery.pull}
            audit(db, project_id, "github.retired", user, row.review, attempt_id)
        task.status, task.version, task.updated_at = "failed", task.version + 1, time.time()
        audit(db, project_id, "delivery.rejected", user, row.review, attempt_id)
        if payload.revision:
            db.flush()
            child = continuations.revision(db, settings, row, user, task.version, "revise:" + row.id)
            return present(db, child)
        return present(db, row)

    @app.get("/api/projects/{project_id}/events")
    def events(project_id: str, offset: int = 0, run_id: str | None = None, db=DB, user=USER):
        get_project(db, project_id)
        scope = []
        if run_id:
            from .runs import scoped_run

            scoped_run(db, project_id, run_id)
            scope = [
                or_(
                    Event.detail["run_id"].as_string() == run_id,
                    Event.attempt_id.in_(select(Attempt.id).where(Attempt.run_id == run_id)),
                )
            ]
        return [
            present(db, row)
            for row in db.scalars(
                select(Event)
                .where(Event.project_id == project_id, *scope)
                .order_by(Event.created_at.desc(), Event.id)
                .offset(max(0, offset))
                .limit(100)
            )
        ]

    @app.get("/api/projects/{project_id}/usage")
    def usage(
        project_id: str,
        run_id: str | None = Query(default=None, min_length=1, max_length=32),
        attempt_id: str | None = Query(default=None, min_length=1, max_length=32),
        window_minutes: int = Query(default=0, ge=0, le=10080),
        include_efficiency: bool = False,
        db=DB,
        user=USER,
    ):
        from .telemetry import usage_report

        project = get_project(db, project_id)
        if run_id:
            from .runs import scoped_run

            scoped_run(db, project_id, run_id)
        if attempt_id:
            row = attempt_for(db, project_id, attempt_id)
            if run_id and row.run_id != run_id:
                raise Rejected("Attempt is not part of this run")
        # Authorization and scope validation happen on every request before sharing results.
        result = reports.read(
            (project_id, run_id, attempt_id, window_minutes, include_efficiency),
            lambda: usage_report(
                db,
                project_id,
                run_id,
                attempt_id=attempt_id,
                window_minutes=window_minutes,
                include_efficiency=include_efficiency,
            ),
        )
        if not include_efficiency:
            return result
        from .efficiency import top_projects

        # Project rankings depend on the requesting account. Do not mutate a shared report.
        projects = (
            []
            if run_id or attempt_id
            else top_projects(
                db,
                None if user == settings.username else user,
                result["window_start"],
                result["observed_at"],
                project,
                result["efficiency"]["tokens"],
            )
        )
        return {**result, "efficiency": {**result["efficiency"], "top_projects": projects}}

    # Serve built assets from the same origin; no credentials stored in localStorage.
    web = Path(os.environ.get("FACTORY_WEB_DIST", str(Path(__file__).resolve().parents[2] / "web" / "dist")))
    if (web / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=web / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "API endpoint not found")
        if not (web / "index.html").is_file():
            raise HTTPException(503, "Build factory/web first or start the Vite development server")
        return FileResponse(web / "index.html")

    return app
