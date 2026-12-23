"""Single-host, separate-process runner. A queued Attempt is the durable command outbox.

Local runtime executes trusted repositories only. No upstream push or merge occurs.
After an unclean runner shutdown, running attempts become unknown and remain fenced.
"""

import fcntl
import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from .db import connect
from .domain import audit, control
from .execution import Unconfirmed, cleanup_group, diagnostic, private_json
from .gitops import git, mirror_path, redact, resolve, workspace
from .models import Attempt, Control, Project, Run, Task, Usage, identifier
from .runs import reconcile
from .telemetry import record


class Cancelled(Exception):
    pass


class Fenced(Exception):
    pass


class Runner:
    def __init__(self, settings):
        self.settings = settings
        self.engine, self.sessions = connect(settings.database_url)
        self.stopping = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=settings.max_workers)
        self.futures = set()
        self.owners = {}

    def recover(self):
        with self.sessions.begin() as db:
            list(db.scalars(select(Project).order_by(Project.id).with_for_update()))
            for row in db.scalars(select(Attempt).where(Attempt.status == "running")):
                row.status, row.error = (
                    "unknown",
                    "Runner restarted; inspect archived process state before retry",
                )
                task = db.get(Task, row.task_id)
                task.status, task.version = "blocked", task.version + 1
                audit(db, row.project_id, "attempt.unknown", "runner", {"reason": row.error}, row.id)

    def tick(self):
        broken = []
        for future in list(self.futures):
            if future.done():
                attempt_id = self.owners.pop(future, None)
                if attempt_id and (future.cancelled() or future.exception()):
                    broken.append(attempt_id)
                self.futures.remove(future)
        with self.sessions.begin() as db:
            control(db)
            state = db.execute(select(Control).where(Control.id == 1).with_for_update()).scalar_one()
            state.runner_heartbeat = time.time()
            list(db.scalars(select(Project).order_by(Project.id).with_for_update()))
            for attempt_id in broken:
                row = db.get(Attempt, attempt_id)
                if row and row.status == "running":
                    row.status, row.error = (
                        "unknown",
                        "Executor failed before confirming completion; reconcile before retry",
                    )
                    task = db.get(Task, row.task_id)
                    task.status, task.version = "blocked", task.version + 1
                    audit(db, row.project_id, "attempt.unknown", "runner", {"reason": row.error}, row.id)
            reconcile(db, self.settings)
            # Cancellation is effective even while admission is paused.
            for row in db.scalars(
                select(Attempt).where(Attempt.status == "queued", Attempt.cancel_requested.is_(True))
            ):
                row.status, row.ended_at = "cancelled", time.time()
                task = db.get(Task, row.task_id)
                task.status, task.version = "cancelled", task.version + 1
                audit(db, row.project_id, "attempt.cancelled", "runner", attempt_id=row.id)
            used = db.scalar(
                select(func.coalesce(func.sum(Usage.input_tokens + Usage.output_tokens), 0)).where(
                    Usage.final_evaluation.is_(False)
                )
            )
            if state.paused or (state.token_limit and used >= state.token_limit):
                return
            if db.scalar(select(Attempt.id).where(Attempt.status == "unknown").limit(1)):
                return  # An orphan may still consume a slot; fail closed until operator recovery.
            if len(self.futures) >= self.settings.max_workers:
                return
            busy = aliased(Attempt)
            active = (
                select(func.count())
                .select_from(busy)
                .where(busy.run_id == Attempt.run_id, busy.status == "running")
                .correlate(Attempt)
                .scalar_subquery()
            )
            queued = db.scalar(
                select(Attempt)
                .outerjoin(Run, Run.id == Attempt.run_id)
                .where(
                    Attempt.status == "queued",
                    Attempt.cancel_requested.is_(False),
                    or_(
                        Attempt.run_id.is_(None),
                        and_(Run.state == "running", Run.desired_state == "running", active < Run.workers),
                    ),
                )
                .order_by(Attempt.created_at)
                .limit(1)
                .with_for_update()
            )
            if not queued:
                return
            queued.status, queued.generation = "running", identifier()
            queued.started_at = queued.heartbeat_at = time.time()
            task = db.get(Task, queued.task_id)
            task.status, task.version = "running", task.version + 1
            audit(
                db, queued.project_id, "session.begin", "runner", {"generation": queued.generation}, queued.id
            )
            attempt_id = queued.id
        future = self.pool.submit(self.execute, attempt_id)
        self.futures.add(future)
        self.owners[future] = attempt_id

    def assignment(self, db, attempt_id, generation):
        scope = db.execute(select(Attempt.project_id, Attempt.run_id).where(Attempt.id == attempt_id)).one()
        db.execute(select(Project).where(Project.id == scope.project_id).with_for_update()).scalar_one()
        run = db.scalar(select(Run).where(Run.id == scope.run_id).with_for_update()) if scope.run_id else None
        row = db.scalar(
            select(Attempt)
            .where(Attempt.id == attempt_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row.status != "running" or row.generation != generation:
            raise Fenced("Assignment state or generation changed")
        return row, run

    def process(self, attempt_id, arguments, directory, name, generation):
        logs = self.settings.data / "attempts" / attempt_id
        logs.mkdir(parents=True, exist_ok=True)
        output = logs / f"{name}.log"
        started = time.monotonic()
        with output.open("wb") as stream:
            process = subprocess.Popen(
                arguments,
                cwd=directory,
                stdout=stream,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                private_json(
                    logs / "process.json",
                    {
                        "pid": process.pid,
                        "started_at": time.time(),
                        "phase": name,
                        "generation": generation,
                    },
                )
                while process.poll() is None:
                    with self.sessions.begin() as db:
                        row, run = self.assignment(db, attempt_id, generation)
                        row.heartbeat_at = time.time()
                        if row.runtime == "agensh":
                            from .acp_telemetry import ingest

                            ingest(db, self.settings, row)
                        cancel = row.cancel_requested
                        timeout = run.timeout if run else self.settings.timeout
                    if cancel or self.stopping.is_set():
                        raise Cancelled("Cancellation requested")
                    if time.monotonic() - started > timeout + (15 if name == "agent-acp" else 0):
                        raise TimeoutError("Execution exceeded FACTORY_TASK_TIMEOUT")
                    if output.stat().st_size > 20 * 1024 * 1024:
                        raise ValueError("Worker output exceeded 20 MiB limit")
                    time.sleep(0.2)
                return process.returncode, output
            finally:
                cleanup_group(process)

    def capture_usage(self, db, row, output):
        observed = False
        for index, line in enumerate(output.read_text(errors="replace").splitlines()):
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("type") == "turn.completed":
                observed = True
                usage = item.get("usage") or {}
                record(
                    db, row.project_id, f"codex:{row.id}:{index}", {"agent": "codex", "usage": usage}, row.id
                )
        if not observed:
            record(db, row.project_id, f"codex:{row.id}:missing", {"agent": "codex"}, row.id)

    def execute(self, attempt_id):
        generation = None
        directory = self.settings.data / "attempts" / attempt_id
        phase = "assignment"
        try:
            with self.sessions() as db:
                row = db.get(Attempt, attempt_id)
                project = db.get(Project, row.project_id)
                task = db.get(Task, row.task_id)
                generation = row.generation
                run = db.get(Run, row.run_id) if row.run_id else None
                if row.status != "running" or not generation:
                    raise Fenced("Attempt is no longer assigned")
                prompt = (
                    f"Task: {task.title}\n\n{task.description}\n\nAcceptance criteria:\n{task.criteria}\n\n"
                    "Read AGENTS.md and applicable repository instructions. Work only in this isolated clone. "
                    "Do not push, deploy, change secrets, or start subagents. Make the smallest useful change. "
                    "Report what you changed and verified."
                )
            phase = "receipt"
            directory.mkdir(parents=True, exist_ok=True)
            try:
                with os.fdopen(
                    os.open(directory / "execution.receipt", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
                ) as receipt:
                    json.dump({"attempt_id": row.id, "generation": generation, "run_id": row.run_id}, receipt)
                    receipt.flush()
                    os.fsync(receipt.fileno())
            except FileExistsError:
                raise Unconfirmed("Execution receipt already exists. Reconcile before retry") from None
            with self.sessions.begin() as db:
                active, _ = self.assignment(db, attempt_id, generation)
                if active.cancel_requested:
                    raise Cancelled("Cancelled before receiver started")
                audit(
                    db,
                    active.project_id,
                    "attempt.received",
                    "runner",
                    {"generation": generation, "run_id": row.run_id},
                    attempt_id,
                )
            phase = "workspace"
            path, base, branch = workspace(self.settings, project, row)
            with self.sessions.begin() as db:
                active, _ = self.assignment(db, attempt_id, generation)
                active.workspace, active.branch = str(path), branch
                if row.runtime != "sync":
                    active.base_sha = base
            if row.runtime == "sync":
                from .source_sync import import_source

                phase = "source-sync"
                conflict = import_source(self.settings, project, row, path, base)
                if conflict:
                    with self.sessions.begin() as db:
                        self.assignment(db, attempt_id, generation)
                        db.add(conflict)
                        db.flush()
                        audit(db, project.id, "source.conflict", "runner", {"id": conflict.id}, row.id)
                    raise ValueError("Source merge failed. Inspect the conflict queue")
            if row.runtime == "agensh":
                phase = "agent-acp"
                from .acp_dispatch import command, confirmed

                code, _ = self.process(
                    attempt_id, command(self.settings, run, row, prompt), path, "agent-acp", generation
                )
                with self.sessions.begin() as db:
                    active, _ = self.assignment(db, attempt_id, generation)
                    from .acp_telemetry import ingest

                    ingest(db, self.settings, active, finished=True)
                if code != 0 or not confirmed(self.settings, row):
                    raise ValueError(
                        "Agensh ACP receiver did not confirm successful completion; inspect private adapter.log"
                    )
            elif row.runtime == "codex":
                phase = "agent"
                model_args = ["--model", run.model] if run and run.model else []
                code, output = self.process(
                    attempt_id,
                    [
                        self.settings.codex_binary,
                        "exec",
                        "--json",
                        "--sandbox",
                        "workspace-write",
                        "--no-subagents",
                        "--ignore-user-config",
                        "--ephemeral",
                        *model_args,
                        "--",
                        prompt,
                    ],
                    path,
                    "agent",
                    generation,
                )
                with self.sessions.begin() as db:
                    active, _ = self.assignment(db, attempt_id, generation)
                    self.capture_usage(db, active, output)
                if code != 0:
                    raise ValueError("Codex failed; private agent.log contains diagnostics")
            phase = "commit"
            git(path, "add", "--all")
            if git(path, "status", "--porcelain"):
                git(path, "commit", "--no-verify", "-m", f"Factory: {task.title[:150]}")
            head = resolve(path, "HEAD")
            checks = []
            for index, check in enumerate(run.checks if run else project.checks):
                phase = f"check-{index}"
                code, output = self.process(attempt_id, check, path, f"check-{index}", generation)
                checks.append(
                    {
                        "command": check,
                        "exit_code": code,
                        "head_sha": head,
                        "output": redact(output.read_text(errors="replace")[-4000:]),
                    }
                )
            phase = "verify"
            if git(path, "status", "--porcelain") or resolve(path, "HEAD") != head:
                raise ValueError("Acceptance command changed the revision or checkout; evidence invalid")
            phase = "publish"
            git(
                path,
                "push",
                str(mirror_path(self.settings, project)),
                f"{head}:refs/heads/{branch}",
                timeout=60,
            )
            with self.sessions.begin() as db:
                active, _ = self.assignment(db, attempt_id, generation)
                active.head_sha, active.checks = head, checks
                if active.cancel_requested:
                    raise Cancelled("Cancelled before delivery")
                if not checks or any(check["exit_code"] != 0 for check in checks):
                    active.error = "Acceptance checks failed or missing"
                result = "review" if checks and all(c["exit_code"] == 0 for c in checks) else "failed"
                self.finish(db, active, result)
        except Fenced:
            return  # A stale receiver cannot publish results or change its successor's task.
        except Exception as error:
            if isinstance(error, Unconfirmed) and phase != "receipt":
                phase = "cleanup"
            diagnostic(directory, phase, generation, error)
            with self.sessions.begin() as db:
                try:
                    active, _ = self.assignment(db, attempt_id, generation)
                except Fenced:
                    return
                if active.runtime == "agensh":
                    from .acp_telemetry import ingest

                    ingest(db, self.settings, active, finished=True)
                message = (
                    type(error).__name__
                    if isinstance(error, (OSError, subprocess.SubprocessError))
                    and not isinstance(error, TimeoutError)
                    else redact(error)
                )
                active.error = f"{phase}: {message}"
                if isinstance(error, Unconfirmed):
                    active.status = "unknown"
                    task = db.get(Task, active.task_id)
                    task.status, task.version, task.updated_at = "blocked", task.version + 1, time.time()
                    audit(
                        db,
                        active.project_id,
                        "attempt.unknown",
                        "runner",
                        {"phase": phase, "reason": active.error},
                        active.id,
                    )
                else:
                    self.finish(db, active, "cancelled" if isinstance(error, Cancelled) else "failed")

    def finish(self, db, row, result):
        row.status, row.ended_at, row.heartbeat_at = result, time.time(), time.time()
        task = db.get(Task, row.task_id)
        task.status, task.version, task.updated_at = result, task.version + 1, time.time()
        audit(db, row.project_id, "session.end", "runner", {"status": result, "reason": row.error}, row.id)

    def run(self):
        lockfile = self.settings.data / "runner.lock"
        with lockfile.open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Another runner owns this data directory") from None
            self.recover()
            try:
                while not self.stopping.is_set():
                    self.tick()
                    self.stopping.wait(1)
            finally:
                self.stopping.set()
                self.pool.shutdown(wait=True)
                self.engine.dispose()
