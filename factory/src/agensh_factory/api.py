"""Operator HTTP boundary. Long-running attempts are consumed by the separate runner."""

import os
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select, update

from . import approval
from .attempt_pages import attempt_page
from .auth import COOKIE, MAX_AGE, Auth
from .config import Settings
from .db import connect, ready
from .domain import Rejected, audit, control, dependencies, edit_task, enqueue, get_project, get_task
from .gitops import (
    GitError,
    conflict_check,
    create_mirror,
    diff,
    integrate,
    inventory,
    mirror_path,
    resolve,
    safe_check,
)
from .models import Attempt, Conflict, Delivery, Event, Membership, Project, Run, Task, present
from .permissions import authorize, project_view, register_permissions, visible_projects
from .schemas import (
    ConflictInput,
    ControlInput,
    Dispatch,
    Login,
    ProjectChecks,
    ProjectInput,
    Review,
    TaskEdit,
    TaskInput,
)
from .sources import prepare_repository, registry, source_head


def create_app(settings: Settings | None = None):
    settings = settings or Settings.load()
    engine, sessions = connect(settings.database_url)
    auth = Auth(settings)

    @asynccontextmanager
    async def lifespan(app):
        yield
        engine.dispose()

    app = FastAPI(title="SWE-Agent-Factory", version="0.2.0", lifespan=lifespan)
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

    DB = Depends(database)

    def authenticated(request: Request, db=DB):
        return authorize(db, request, settings, auth.require(db, request))

    USER = Depends(authenticated)
    from .budget_api import register_budget_routes
    from .capacity import register_capacity
    from .history import register_history_routes
    from .run_api import register_run_routes
    from .session_queries import register_sessions
    from .source_sync import register_source_routes

    register_budget_routes(app, DB, USER, settings)
    register_capacity(app, DB, USER, settings)
    register_sessions(app, DB, USER)
    register_history_routes(app, DB, USER, settings)
    register_run_routes(app, DB, USER, settings)
    register_source_routes(app, DB, USER, settings)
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
        fresh = row.runner_heartbeat is not None and time.time() - row.runner_heartbeat < 15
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
            "codex_available": shutil.which(settings.codex_binary) is not None,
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
        audit(db, project.id, "project.created", user, {"name": project.name})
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

    @app.put("/api/projects/{project_id}/checks")
    def project_checks(project_id: str, payload: ProjectChecks, db=DB, user=USER):
        project = db.execute(
            select(Project).where(Project.id == project_id).with_for_update()
        ).scalar_one_or_none()
        if project is None:
            raise Rejected("Project not found")
        if db.scalar(
            select(Attempt.id)
            .where(
                Attempt.project_id == project_id,
                Attempt.status.in_(["queued", "running", "review", "unknown"]),
            )
            .limit(1)
        ):
            raise Rejected("Finish or resolve active attempts before changing acceptance policy")
        project.checks = payload.checks
        audit(db, project_id, "project.checks_updated", user, {"count": len(payload.checks)})
        return project_view(project, db.info["role"])

    @app.post("/api/projects/{project_id}/tasks", status_code=201)
    def add_task(project_id: str, payload: TaskInput, db=DB, user=USER):
        get_project(db, project_id)
        values = payload.model_dump()
        values["dependencies"] = dependencies(db, project_id, payload.dependencies)
        task = Task(project_id=project_id, **values)
        db.add(task)
        db.flush()
        audit(db, project_id, "task.created", user, {"task_id": task.id, "title": task.title})
        return present(db, task)

    @app.put("/api/projects/{project_id}/tasks/{task_id}")
    def update_task(project_id: str, task_id: str, payload: TaskEdit, db=DB, user=USER):
        edit_task(db, project_id, task_id, payload.version, payload.model_dump(exclude={"version"}), user)
        db.expire_all()
        return present(db, get_task(db, project_id, task_id))

    @app.post("/api/projects/{project_id}/tasks/{task_id}/dispatch", status_code=202)
    def dispatch(project_id: str, task_id: str, payload: Dispatch, db=DB, user=USER):
        get_project(db, project_id)
        if payload.runtime == "codex" and not shutil.which(settings.codex_binary):
            raise HTTPException(409, "Codex executable unavailable on API host; configure runner first")
        return present(
            db,
            enqueue(
                db,
                project_id,
                task_id,
                payload.version,
                payload.runtime,
                payload.idempotency_key,
                user,
                payload.run_id,
            ),
        )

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
        db=DB,
        user=USER,
    ):
        """Read older history; refresh without a cursor to see newer inserts."""
        return attempt_page(db, settings.signing_key, project_id, run_id, limit, cursor)

    def attempt_for(db, project_id, attempt_id):
        row = db.get(Attempt, attempt_id)
        if row is None or row.project_id != project_id:
            raise Rejected("Attempt not found in project")
        return row

    @app.get("/api/projects/{project_id}/attempts/{attempt_id}")
    def attempt_detail(project_id: str, attempt_id: str, db=DB, user=USER):
        from .leases import command_status

        row = attempt_for(db, project_id, attempt_id)
        return {
            **present(db, row),
            "command": command_status(db, row),
            "delivery": approval.view(db, row, user),
        }

    @app.post("/api/projects/{project_id}/attempts/{attempt_id}/cancel")
    def cancel(project_id: str, attempt_id: str, db=DB, user=USER):
        row = db.scalar(
            select(Attempt)
            .where(Attempt.project_id == project_id, Attempt.id == attempt_id)
            .with_for_update()
        )
        if not row or row.project_id != project_id:
            raise Rejected("Attempt not found in project")
        if row.cancel_requested or row.status == "cancelled":
            return {"status": "cancelled" if row.status == "cancelled" else "requested"}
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
        if project.require_pr or (row.run_id and db.get(Run, row.run_id).delivery == "gitea"):
            response.status_code = 202
            return approval.request(db, settings, row, payload, user)
        approval.ensure_unlocked(db, project.id)
        if row.status != "review" or row.head_sha != payload.head_sha:
            raise Rejected("Attempt is not reviewable at this revision")
        if row.runtime == "sync":
            if source_head(settings, project) != row.source_sha:
                raise Rejected("Source branch changed. Reject this revision and request a fresh sync")
        commands = db.get(Run, row.run_id).checks if row.run_id else project.checks
        if (
            not row.checks
            or [c.get("command") for c in row.checks] != commands
            or any(
                type(check.get("exit_code")) is not int
                or check["exit_code"] != 0
                or check.get("head_sha") != row.head_sha
                for check in row.checks
            )
        ):
            raise Rejected("All acceptance checks must pass on the reviewed revision")
        task = get_task(db, project_id, row.task_id)
        if task.status != "review":
            raise Rejected("Task is not awaiting review")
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
            "actor": user,
            "reason": payload.reason,
            "head_sha": payload.head_sha,
            "at": time.time(),
        }
        row.status, task.status = "accepted", "done"
        task.version += 1
        task.updated_at = time.time()
        audit(db, project_id, "delivery.accepted", user, row.review, attempt_id)
        return present(db, row)

    @app.post("/api/projects/{project_id}/attempts/{attempt_id}/withdraw", status_code=202)
    def withdraw(project_id: str, attempt_id: str, payload: Review, db=DB, user=USER):
        db.get(Project, project_id, with_for_update=True)
        return approval.withdraw(db, attempt_for(db, project_id, attempt_id), payload, user)

    @app.post("/api/projects/{project_id}/attempts/{attempt_id}/reject")
    def reject(project_id: str, attempt_id: str, payload: Review, db=DB, user=USER):
        get_project(db, project_id)
        db.execute(select(Project).where(Project.id == project_id).with_for_update()).scalar_one()
        row = attempt_for(db, project_id, attempt_id)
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
        delivery = db.get(Delivery, row.id)
        if delivery:
            delivery.state = "rejected"
        row.review = {
            "actor": user,
            "reason": payload.reason,
            "head_sha": payload.head_sha,
            "at": time.time(),
        }
        task = get_task(db, project_id, row.task_id)
        task.status, task.version, task.updated_at = "failed", task.version + 1, time.time()
        audit(db, project_id, "delivery.rejected", user, row.review, attempt_id)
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

    @app.get("/api/projects/{project_id}/progress")
    def progress(project_id: str, run_id: str | None = None, db=DB, user=USER):
        get_project(db, project_id)
        if run_id:
            from collections import Counter

            from .runs import scoped_run

            scoped_run(db, project_id, run_id)
            latest = {
                row.task_id: row.status
                for row in db.scalars(
                    select(Attempt).where(Attempt.run_id == run_id).order_by(Attempt.created_at, Attempt.id)
                )
            }
            mapping = {"accepted": "done", "rejected": "failed", "queued": "assigned"}
            counts = dict(Counter(mapping.get(status, status) for status in latest.values()))
            return {
                "counts": counts,
                "total": len(latest),
                "accepted": counts.get("done", 0),
                "observed_at": time.time(),
                "source": "latest-run-attempt-per-task",
            }
        counts = dict(
            db.execute(
                select(Task.status, func.count()).where(Task.project_id == project_id).group_by(Task.status)
            ).all()
        )
        total = sum(counts.values())
        return {
            "counts": counts,
            "total": total,
            "accepted": counts.get("done", 0),
            "observed_at": time.time(),
            "source": "factory-state",
        }

    @app.get("/api/projects/{project_id}/git")
    def git_inventory(project_id: str, db=DB, user=USER):
        project = get_project(db, project_id)
        return {**inventory(mirror_path(settings, project), project.base_branch), "observed_at": time.time()}

    @app.get("/api/projects/{project_id}/diff")
    def git_diff(project_id: str, base: str, head: str, db=DB, user=USER):
        project = get_project(db, project_id)
        return diff(mirror_path(settings, project), base, head)

    @app.get("/api/projects/{project_id}/conflicts")
    def conflicts(project_id: str, db=DB, user=USER):
        project = get_project(db, project_id)
        rows = list(
            db.scalars(
                select(Conflict)
                .where(Conflict.project_id == project_id)
                .order_by(Conflict.checked_at.desc())
                .limit(100)
            )
        )
        output = []
        for row in rows:
            value = present(db, row)
            try:
                value["stale"] = (
                    resolve(mirror_path(settings, project), row.base_ref) != row.base_sha
                    or resolve(mirror_path(settings, project), row.head_ref) != row.head_sha
                )
            except GitError:
                value["stale"] = True
            output.append(value)
        return output

    @app.post("/api/projects/{project_id}/conflicts", status_code=201)
    def check_conflict(project_id: str, payload: ConflictInput, db=DB, user=USER):
        project = get_project(db, project_id)
        result = conflict_check(mirror_path(settings, project), payload.base, payload.head)
        row = Conflict(
            project_id=project_id, base_ref=payload.base, head_ref=payload.head, owner=user, **result
        )
        db.add(row)
        db.flush()
        audit(db, project_id, "conflict.checked", user, {"id": row.id, "status": row.status})
        return present(db, row)

    @app.get("/api/projects/{project_id}/usage")
    def usage(
        project_id: str,
        run_id: str | None = Query(default=None, min_length=1, max_length=32),
        attempt_id: str | None = Query(default=None, min_length=1, max_length=32),
        window_minutes: int = Query(default=0, ge=0, le=10080),
        db=DB,
        user=USER,
    ):
        from .telemetry import usage_report

        get_project(db, project_id)
        if run_id:
            from .runs import scoped_run

            scoped_run(db, project_id, run_id)
        if attempt_id:
            row = attempt_for(db, project_id, attempt_id)
            if run_id and row.run_id != run_id:
                raise Rejected("Attempt is not part of this run")
        return usage_report(db, project_id, run_id, attempt_id=attempt_id, window_minutes=window_minutes)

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
