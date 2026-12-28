"""Single-host, separate-process runner. A queued Attempt is the durable command outbox.

Only explicitly configured GitHub runs can publish an external pull request.
On restart, fence every uncertain receiver. Only untouched local handoffs can be redelivered.
"""

import fcntl
import json
import logging
import os
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress

from sqlalchemy import delete, or_, select
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from . import (
    affected_ci,
    availability,
    baseline,
    checkpoints,
    learning,
    maintenance,
    parallel,
    plans,
    preparation,
    redelivery,
    repairs,
    verification,
)
from .activity import Recorder
from .assignment import direct_command, identity, instructions, verify_checkout, verify_read_only
from .budget import interrupt_if_exhausted
from .capacity import Processes
from .check_output import CheckOutput
from .conflict_jobs import advance as check_next
from .container_stats import observe as observe_containers
from .db import connect, write
from .domain import Rejected, audit
from .evidence import check_excerpt
from .evidence import index as index_evidence
from .execution import CleanupUnconfirmed, Unconfirmed, cleanup_group, diagnostic, private_json
from .github_sync import advance as sync_github
from .gitops import GitError, git, mirror_path, redact, resolve, worker_environment, workspace
from .integration import advance as integrate_next
from .leases import Fenced, fence, renew
from .models import PR_DELIVERIES, Attempt, Control, Project, Run, Task, WorkerSnapshot
from .optimization import ToolWatch
from .preflight import harness
from .prepare import advance
from .runs import reconcile
from .scheduler import Admission
from .worktrees import observe as observe_checkout


def completed(future, name):
    if not future:
        return True
    if not future.done():
        return False
    # Let the next controller read committed state and leases. Never blindly
    # repeat the operation that failed or log SQL parameters from its exception.
    try:
        future.result()
    except Exception as exc:
        logging.error("Factory %s failed (%s). Rechecking durable state", name, type(exc).__name__)
    return True


class Cancelled(Exception):
    pass


class AcpStartupError(Exception):
    """The receiver exited before a grant. Its final receipt still needs verification."""


class Runner:
    def __init__(self, settings):
        self.settings = settings
        self.engine, self.sessions = connect(settings.database_url)
        self.stopping = threading.Event()
        self.refresh_harness = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=settings.max_workers)
        self.futures = set()
        self.owners = {}
        self.reconcile_ids = set()
        self.generations = {}
        self.processes = Processes()

    def recover(self):
        with write(self.sessions) as db:
            maintenance.writable(db)
            db.execute(delete(WorkerSnapshot).where(WorkerSnapshot.id.in_((3, 4))))
            list(db.scalars(select(Project).order_by(Project.id).with_for_update()))
            for row in db.scalars(select(Attempt).where(Attempt.status == "running").with_for_update()):
                if redelivery.requeue(self, db, row, "worker_restart"):
                    continue
                fence(db, row, "Runner restarted; inspect archived process state before retry")

    def observe_harness(self):
        from .model_registry import discover

        self.refresh_harness.clear()
        # Never block cancellation or slot renewals on an external CLI.
        try:
            version = harness(self.settings, "codex")
        except Rejected:
            version = None
        samples = {"codex": bool(version), "version": version, "models": None}
        if version:
            with self.sessions() as db:
                active = db.scalar(
                    select(Run.id)
                    .where(
                        or_(Run.auto_recover.is_(True), Run.quota_pool_id.is_not(None)),
                        Run.runtime.in_(("codex", "agensh", "auto")),
                        Run.state.in_(("running", "starting")),
                    )
                    .limit(1)
                )
            if active:
                from .model_registry import quota_snapshot

                samples["quota"] = quota_snapshot(None)
                samples["models"] = discover(self.settings.codex_binary, quota=samples["quota"])
            else:
                samples["models"] = discover(self.settings.codex_binary)
        with self.sessions.begin() as db:
            availability.publish(db, availability.CODEX, samples)
            if "quota" in samples:
                self.refresh_harness.clear()

    def observe_antigravity(self):
        from .antigravity import discover

        samples = discover(self.settings)
        with self.sessions.begin() as db:
            availability.publish(db, availability.ANTIGRAVITY, samples)

    def controls(self):
        advance(self.sessions, self.settings)
        integrate_next(self.sessions, self.settings)

    def tick(self, *, controls=True):
        if controls:
            with self.sessions() as db:
                maintenance.writable(db)
            self.controls()
            sync_github(self.sessions, self.settings)
            check_next(self.sessions, self.settings)
        queued = None
        for future in list(self.futures):
            if future.done():
                attempt_id = self.owners.pop(future, None)
                if attempt_id:
                    # A finished receiver must have made a terminal transition. A
                    # fenced return can also leave a running assignment behind.
                    self.reconcile_ids.add(attempt_id)
                    self.generations.pop(attempt_id, None)
                self.futures.remove(future)
        broken = self.reconcile_ids.copy()
        observation = self.processes.observe()
        with write(self.sessions) as db:
            state = db.execute(select(Control).where(Control.id == 1).with_for_update()).scalar_one()
            maintenance.writable(db)
            state.runner_heartbeat = time.time()
            if observation is not None:
                db.merge(observation)
            list(db.scalars(select(Project).order_by(Project.id).with_for_update()))
            for row in db.scalars(
                select(Attempt)
                .where(
                    Attempt.status == "running",
                    or_(Attempt.id.in_(broken), Attempt.lease_until <= time.time()),
                )
                .with_for_update()
            ):
                if row.id in broken and redelivery.requeue(self, db, row, "lost_ack"):
                    continue
                expired = row.lease_until is not None and row.lease_until <= time.time()
                reason = (
                    "Assignment lease expired" if expired else "Executor failed before confirming completion"
                )
                fence(db, row, reason + ". Reconcile before retry")
            reconcile(db, self.settings)
            # Cancellation is effective even while admission is paused.
            for row in db.scalars(
                select(Attempt).where(Attempt.status == "queued", Attempt.cancel_requested.is_(True))
            ):
                row.status, row.ended_at = "cancelled", time.time()
                task = db.get(Task, row.task_id)
                task.status, task.version = "cancelled", task.version + 1
                audit(db, row.project_id, "attempt.cancelled", "runner", attempt_id=row.id)
            if not state.paused:
                plans.advance(db, self.settings)
            if not state.paused and len(self.futures) < self.settings.max_workers:
                scheduler = Admission(db, self.settings.max_workers, self.settings)
                queued = scheduler.next()
                if scheduler.needs_probe:
                    self.refresh_harness.set()
            if queued:
                attempt_id, generation = queued.id, queued.generation
                # If COMMIT succeeds but the ACK is lost, the next tick sees
                # an ownerless assignment and reconciles it before any new dispatch.
                self.reconcile_ids.add(attempt_id)
        self.reconcile_ids.difference_update(broken)
        if not queued:
            return
        self.generations[attempt_id] = generation
        future = self.pool.submit(self.execute, attempt_id)
        self.futures.add(future)
        self.owners[future] = attempt_id
        self.reconcile_ids.discard(attempt_id)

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
        renew(db, row, generation)
        return row, run

    def checkpoint(self, attempt_id, generation, *, launch=False):
        with write(self.sessions) as db:
            active, run = self.assignment(db, attempt_id, generation)
            interrupt_if_exhausted(db, active, run)
            cancel = active.cancel_requested
            pooled = bool(launch and run and run.quota_pool_id)
            if pooled and not cancel:
                self.authorize_agent(db, active, run, mark=True)
        if cancel or self.stopping.is_set():
            raise Cancelled("Cancellation requested before execution")
        return pooled

    def authorize_agent(self, db, row, run, *, mark=False):
        if row.cancel_requested or self.stopping.is_set():
            raise Cancelled("Cancellation requested before execution")
        if not repairs.can_assign(db, self.settings, row.project_id, row.requested_by):
            raise Cancelled("The assigning operator no longer has project access")
        if blocked := repairs.model_block(db, row, run):
            raise Cancelled(blocked)
        if run and run.quota_pool_id:
            from .quota import launch_hold

            if reason := launch_hold(db, row, run, mark=mark):
                raise Cancelled("Quota pool launch blocked: " + reason)

    def process(
        self,
        attempt_id,
        arguments,
        directory,
        name,
        generation,
        *,
        archive=None,
        watch=None,
        activity=None,
        env=None,
        lessons=(),
    ):
        pooled = self.checkpoint(attempt_id, generation, launch=name in ("agent", "agent-acp"))
        logs = self.settings.data / "attempts" / attempt_id
        logs.mkdir(parents=True, exist_ok=True)
        output = logs / f"{name}.log"
        started = time.monotonic()
        check = name.startswith(("check-", "base-check-", "baseline-", "setup-"))
        direct_timeout = None
        with ExitStack() as files:
            process = None
            snapshots = None
            awaiting_grant = name == "agent-acp"
            release_hold = False
            try:
                with ExitStack() as launch:
                    if name in ("agent", "agent-acp"):
                        db = launch.enter_context(write(self.sessions))
                        # Use the same lock as global model policy updates and admission.
                        db.get(Control, 1, with_for_update=True)
                        active, run = self.assignment(db, attempt_id, generation)
                        self.authorize_agent(db, active, run)
                        learning.validate_launch(db, self.settings, active, run, lessons)
                        if name == "agent":
                            learning.record_use(db, active, lessons)
                    saved = files.enter_context(
                        os.fdopen(
                            os.open(output, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "wb", buffering=0
                        )
                    )
                    # The child writes raw output to an anonymous file. Live and
                    # historical readers use only the named, filtered snapshots.
                    stream = files.enter_context(tempfile.TemporaryFile(dir=logs)) if check else saved
                    snapshots = CheckOutput(output, stream) if check else None
                    process = subprocess.Popen(
                        arguments,
                        cwd=directory,
                        stdout=stream,
                        stderr=subprocess.DEVNULL if env is not None else subprocess.STDOUT,
                        stdin=subprocess.PIPE if name == "agent-acp" else archive or subprocess.DEVNULL,
                        start_new_session=True,
                        env=env if env is not None else worker_environment(),
                    )
                self.processes.add(attempt_id, generation, process)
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
                    needs_grant = name == "agent-acp" and process.stdin and not process.stdin.closed
                    with write(self.sessions) as db:
                        if needs_grant:
                            db.get(Control, 1, with_for_update=True)
                        row, run = self.assignment(db, attempt_id, generation)
                        if row.runtime == "agensh" and name == "agent-acp":
                            from .acp_telemetry import ingest

                            ingest(db, self.settings, row)
                            if needs_grant and not self.stopping.is_set():
                                from .acp_dispatch import grant

                                interrupt_if_exhausted(db, row, run)
                                self.authorize_agent(db, row, run)
                                learning.validate_launch(db, self.settings, row, run, lessons)
                                # Only a False return proves no grant was written. A
                                # partial write or rolled-back audit can hide a grant.
                                awaiting_grant = False
                                if grant(logs / "acp", row, process.stdin):
                                    process.stdin.close()
                                    learning.record_use(db, row, lessons)
                                    audit(
                                        db,
                                        row.project_id,
                                        "attempt.granted",
                                        "runner",
                                        {"generation": generation, "slot": row.slot},
                                        row.id,
                                    )
                                else:
                                    awaiting_grant = True
                        elif row.runtime == "antigravity" and name == "agent":
                            from .antigravity_stream import ingest

                            ingest(db, row, output, activity=activity)
                        elif row.runtime == "codex" and name == "agent":
                            from .codex_telemetry import ingest

                            ingest(db, row, output, watch=watch, activity=activity)
                        if not run and direct_timeout is None:
                            direct_timeout = (
                                preparation.timings(db, row.project_id)["timeout"]
                                if self.settings.adaptive_timeout
                                else self.settings.timeout
                            )
                        timeout = run.timeout if run else direct_timeout
                        if name in ("agent", "agent-acp") and row.agent_profile:
                            timeout = min(timeout, row.agent_profile.get("timeout") or timeout)
                            if row.agent_profile.get("token_limit") or (run and run.quota_pool_id):
                                interrupt_if_exhausted(db, row, run)
                        cancel = row.cancel_requested
                    if cancel or self.stopping.is_set():
                        raise Cancelled("Cancellation requested")
                    if time.monotonic() - started > timeout + (15 if name == "agent-acp" else 0):
                        raise TimeoutError("Execution exceeded FACTORY_TASK_TIMEOUT")
                    size = os.fstat(stream.fileno()).st_size
                    if size > 20 * 1024 * 1024:
                        raise ValueError("Worker output exceeded 20 MiB limit")
                    if snapshots:
                        with suppress(OSError):
                            snapshots.snapshot(size)
                    time.sleep(0.2)
                if pooled and awaiting_grant and process.returncode == 1:
                    raise AcpStartupError("Agensh ACP receiver failed to open a session")
                return process.returncode, output
            except (Cancelled, Rejected, FileNotFoundError, PermissionError, FileExistsError) as error:
                release_hold = pooled and (
                    process is None or (awaiting_grant and isinstance(error, (Cancelled, Rejected)))
                )
                raise
            finally:
                finished = False
                try:
                    if process:
                        cleanup_group(process)
                        finished = True
                    if release_hold:
                        # ACP cannot prompt before its grant. A crash, lost lease
                        # or uncertain shutdown still keeps the durable charge.
                        from .quota import did_not_start

                        with write(self.sessions) as db:
                            active, _ = self.assignment(db, attempt_id, generation)
                            did_not_start(db, active)
                finally:
                    if process:
                        self.processes.remove(attempt_id, process)
                        if process.stdin:
                            process.stdin.close()
                    if snapshots:
                        with suppress(OSError):
                            snapshots.snapshot(os.fstat(stream.fileno()).st_size, finished=finished)

    @staticmethod
    def capture_usage(db, row, output, *, reason="interrupted", watch=None, activity=None):
        if row.runtime == "antigravity":
            from .antigravity_stream import ingest

            return ingest(db, row, output, reason, activity=activity)
        from .codex_telemetry import ingest

        return ingest(db, row, output, reason, watch=watch, activity=activity)

    def execute(self, attempt_id):
        generation = self.generations.get(attempt_id)
        directory = self.settings.data / "attempts" / attempt_id
        watch = None
        activity = None
        phase = "assignment"
        try:
            with write(self.sessions) as db:
                row, run = self.assignment(db, attempt_id, generation)
                project = db.get(Project, row.project_id)
                task = db.get(Task, row.task_id)
                brief = plans.context(db, task)
                if row.cancel_requested:
                    raise Cancelled("Cancelled before assignment receipt")
                from . import continuations

                if checkpoints.resumed(row):
                    original = checkpoints.verify_child(db, self.settings, project, task, run, row)
                elif row.flow:
                    continuations.source_for(db, self.settings, project, task, run, row.flow)
                if row.runtime in repairs.AGENTS and row.independent_qa and not verification.is_tester(row):
                    from .integration_repair import validate

                    validate(db, self.settings, project, task, run, row, current=True)
                review_context = continuations.requirements(db, row)
                if row.runtime in repairs.AGENTS:
                    self.authorize_agent(db, row, run)
                    lessons = learning.recommend(db, self.settings, row, task, run)
                repair_context = (
                    repairs.prompt_context(db, self.settings, project, task, run, row) if row.repair else ""
                )
            phase = "receipt"
            directory.mkdir(parents=True, exist_ok=True)
            if row.run_id:
                from .ledger import binding

                private_json(directory / "proxy-binding.json", binding(row))
            try:
                with os.fdopen(
                    os.open(directory / "execution.receipt", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
                ) as receipt:
                    json.dump(identity(row), receipt)
                    receipt.flush()
                    os.fsync(receipt.fileno())
            except FileExistsError:
                raise Unconfirmed("Execution receipt already exists. Reconcile before retry") from None
            with write(self.sessions) as db:
                active, _ = self.assignment(db, attempt_id, generation)
                if active.cancel_requested:
                    raise Cancelled("Cancelled before receiver started")
                active.received_at = time.time()
                audit(
                    db,
                    active.project_id,
                    "attempt.received",
                    "runner",
                    {"generation": generation, "run_id": row.run_id},
                    attempt_id,
                )
            phase = "workspace"
            refreshing = row.runtime == "checks" and bool(row.source_sha) and bool(task.plan_step)
            conflicts = []
            joining = (row.flow or {}).get("kind") == "stage" and row.flow.get("incoming")
            path, base, branch = workspace(
                self.settings, project, row, **({"conflicts": conflicts} if joining else {})
            )
            checkout_head = resolve(path, "HEAD") if joining else (row.flow or {}).get("head_sha", base)
            observation = observe_checkout(self.settings, attempt_id, str(path))
            with write(self.sessions) as db:
                active, _ = self.assignment(db, attempt_id, generation)
                active.workspace, active.branch = str(path), branch
                active.checkout = observation
                if row.runtime != "sync" and not refreshing:
                    active.base_sha = base
                if run and run.workflow in ("integrated", "parallel") and task.plan_step:
                    from .staging import active_plan, proposal_base

                    proposal_base(db, active_plan(db, task, run), base)
                if conflicts:
                    issue = conflicts[0]
                    parallel.record(db, active, issue)
                    writable = active.agent_profile["permissions"] == "workspace-write"
                    if writable and parallel.needs_answer(path, issue, task.plan_dialogue):
                        parallel.ask(self, db, active, issue)
                        return
            # Commit the conflict and its audit even if the assigned role cannot resolve it.
            if conflicts and not writable:
                raise Rejected("A conflict needs a writable integration step. Review the project role")
            if row.runtime == "sync" or refreshing:
                if refreshing:
                    from .plan_recheck import apply

                    phase = "plan-recheck"
                    conflict = apply(project, row, path, base)
                else:
                    from .source_sync import import_source

                    phase = "source-sync"
                    conflict = import_source(self.settings, project, row, path, base)
                if conflict:
                    with write(self.sessions) as db:
                        self.assignment(db, attempt_id, generation)
                        db.add(conflict)
                        db.flush()
                        audit(
                            db,
                            project.id,
                            "plan.conflict" if refreshing else "source.conflict",
                            "runner",
                            {"id": conflict.id},
                            row.id,
                        )
                    raise ValueError("Source merge failed. Inspect the conflict queue")
            phase = "setup"
            base_checks = None
            preparation.prepare(self, run, row, project, path)
            precheck = bool(run and run.delivery in PR_DELIVERIES and row.independent_qa)
            if checkpoints.resumed(row) and run and run.delivery == "github":
                from .github_forge import preflight as github_preflight
                from .isolated_ci import remaining

                phase = "forge"
                if remaining(run, original):
                    raise Unconfirmed("Inspect isolated CI for the previous checkpoint before resuming")
                github_preflight(project, run, base, pinned=True)
                precheck = True
            if row.runtime in repairs.AGENTS:
                phase = "instructions"
                assignment_head = (row.repair or {}).get("head_sha", checkout_head)
                prompt = instructions(
                    self.settings,
                    row,
                    task,
                    checkout=path,
                    base=assignment_head,
                    brief=brief,
                    review_context=review_context,
                    lessons=lessons,
                )
                prompt += repair_context
                if run and run.delivery == "gitea" and (row.independent_qa or row.repair or row.flow):
                    from .delivery import before_agent

                    phase = "forge"
                    before_agent(self, run, row, project, base)
                elif run and run.delivery == "github":
                    from .github_forge import preflight as github_preflight

                    phase = "forge"
                    github_preflight(project, run, base, pinned=True)
                    # Use the required Docker receipt before spending tokens on a change.
                    precheck = not (row.agent_profile or {}).get("planning")
            if precheck or (
                row.runtime in repairs.AGENTS and (row.agent_profile or {}).get("baseline_checks")
            ):
                phase = "baseline"
                self.checkpoint(attempt_id, generation)
                if precheck:
                    from .delivery import check_base

                    base_checks = check_base(self, run, row, path, base)
                else:
                    baseline.check(self, run, row, project, path, branch, base)
                with write(self.sessions) as db:
                    active, _ = self.assignment(db, attempt_id, generation)
                    baseline.observed(db, active, "passed")
            if conflicts:
                phase = "integration"
                prompt += parallel.prepare(path, issue)
            if row.runtime in repairs.AGENTS:
                phase = "checkout"
                verify_checkout(self.settings, attempt_id, path, assignment_head)
            if row.runtime == "agensh":
                phase = "agent-acp"
                from .acp_dispatch import command, confirmed

                code, _ = self.process(
                    attempt_id,
                    command(self.settings, run, row, prompt),
                    path,
                    "agent-acp",
                    generation,
                    lessons=lessons,
                )
                with write(self.sessions) as db:
                    active, _ = self.assignment(db, attempt_id, generation)
                    from .acp_telemetry import ingest

                    ingest(db, self.settings, active, finished=True)
                completion = confirmed(directory / "acp", active)
                if not completion or code != 0:
                    raise ValueError(
                        "Agensh ACP receiver did not confirm successful completion; inspect private adapter.log"
                    )
                if completion.get("summary"):
                    with write(self.sessions) as db:
                        active, _ = self.assignment(db, attempt_id, generation)
                        index_evidence(db, active, agent_text=completion["summary"])
            elif row.runtime in ("codex", "antigravity"):
                phase = "agent"
                activity = Recorder(directory, identity(row))
                if row.runtime == "antigravity":
                    from .antigravity import invocation

                    with invocation(self.settings, run, row, prompt) as (command, env, stdin):
                        code, output = self.process(
                            attempt_id,
                            command,
                            path,
                            "agent",
                            generation,
                            archive=stdin,
                            lessons=lessons,
                            env=env,
                            activity=activity,
                        )
                else:
                    watch = ToolWatch(row.agent_profile)
                    code, output = self.process(
                        attempt_id,
                        direct_command(self.settings, run, row, prompt),
                        path,
                        "agent",
                        generation,
                        watch=watch,
                        lessons=lessons,
                        activity=activity,
                    )
                with write(self.sessions) as db:
                    active, _ = self.assignment(db, attempt_id, generation)
                    success = self.capture_usage(
                        db,
                        active,
                        output,
                        reason="completed" if code == 0 else "failed",
                        watch=watch,
                        activity=activity,
                    )
                if not success:
                    if row.runtime == "antigravity":
                        raise ValueError(
                            active.telemetry_error or "Antigravity exited without confirming success"
                        )
                    raise ValueError("Codex did not confirm a successful turn. Inspect private agent.log")
            elif row.runtime not in ("checks", "sync"):
                raise ValueError("Unrecognized execution runtime")
            phase = "commit"
            self.checkpoint(attempt_id, generation)
            read_only = (
                checkpoints.resumed(row) or (row.agent_profile or {}).get("permissions") == "read-only"
            )
            if read_only:
                verify_read_only(path, checkout_head)
            if row.runtime in repairs.AGENTS and not refreshing:
                phase = "plan" if task.plan_id else "clarification"
                unchanged = not git(path, "status", "--porcelain") and (
                    git(path, "rev-parse", "HEAD^{tree}")
                    == git(
                        path,
                        "rev-parse",
                        checkout_head + "^{tree}",
                    )
                )
                with write(self.sessions) as db:
                    active, _ = self.assignment(db, attempt_id, generation)
                    if active.cancel_requested:
                        raise Cancelled("Cancelled before recording a plan response")
                    if verification.is_tester(active):
                        if verification.consume(self, db, active):
                            return
                    elif plans.consume(self, db, active, unchanged=unchanged):
                        return
                phase = "commit"
            if not read_only:
                git(path, "add", "--all")
                if conflicts:
                    if not parallel.complete(path, branch, issue):
                        with write(self.sessions) as db:
                            active, _ = self.assignment(db, attempt_id, generation)
                            if active.cancel_requested:
                                raise Cancelled("Cancelled before recording a merge decision")
                            parallel.ask(self, db, active, issue)
                        return
                elif row.repair and run and run.delivery == "gitea":
                    # Gitea shares status contexts by SHA. Every repair gets a
                    # distinct revision even if Git finds no new file changes.
                    git(path, "commit", "--no-verify", "--allow-empty", "-m", f"Factory repair: {row.id}")
                elif git(path, "status", "--porcelain"):
                    # A task title is internal text. GitHub receives only the identifier.
                    title = task.id if run and run.delivery == "github" else task.title[:150]
                    git(path, "commit", "--no-verify", "-m", f"Factory: {title}")
            head = resolve(path, "HEAD")
            if joining:
                from .staging import contains

                if not contains(path, head, [pin["head_sha"] for pin in (row.flow, *row.flow["incoming"])]):
                    raise Rejected("The submitted change is missing a verified input")
            observation = observe_checkout(self.settings, attempt_id, str(path))
            feedback = affected_ci.observe(self.settings, project, run, row, path, base, head, observation)
            with write(self.sessions) as db:
                active, _ = self.assignment(db, attempt_id, generation)
                active.checkout = observation
                active.affected_ci = feedback
                tracked = checkpoints.save(db, self.settings, project, task, run, active, path, head)
            if run and run.delivery in PR_DELIVERIES:
                from .delivery import stage

                phase = "delivery"
                stage(self, run, row, project, task, path, base, head, branch, base_checks=base_checks)
                return
            commands = run.checks if run else project.checks
            prioritized = (feedback or {}).get("prioritized", [])
            receipts = {}
            # Stable ordering over every configured index, including duplicates. Keep original log IDs.
            for index in sorted(range(len(commands)), key=lambda i: i + 1 not in prioritized):
                check = commands[index]
                phase = f"check-{index}"
                code, output = self.process(attempt_id, check, path, f"check-{index}", generation)
                if resolve(path, "HEAD") != head or git(
                    path, "status", "--porcelain", "--untracked-files=no"
                ):
                    raise ValueError(
                        "Acceptance command changed the revision or tracked files; evidence invalid"
                    )
                receipts[index] = {
                    "command": check,
                    "exit_code": code,
                    "head_sha": head,
                    "output": check_excerpt(output),
                }
                if index + 1 in prioritized:
                    affected_ci.record(self, row, index + 1, code)
                if tracked:
                    checkpoints.progress(self, row, index, code)
            checks = [receipts[i] for i in range(len(commands))]
            phase = "verify"
            self.checkpoint(attempt_id, generation)
            if git(path, "status", "--porcelain") or resolve(path, "HEAD") != head:
                raise ValueError("Acceptance command changed the revision or checkout; evidence invalid")
            phase = "publish"
            with write(self.sessions) as db:
                active, current_run = self.assignment(db, attempt_id, generation)
                if active.cancel_requested:
                    raise Cancelled("Cancelled before delivery")
                if checkpoints.resumed(active):
                    checkpoints.verify_child(db, self.settings, project, task, current_run, active)
                    if head != active.flow["head_sha"]:
                        raise Rejected("Checked revision differs from the checkpoint")
                elif pinned := active.repair or active.flow:
                    repairs.verify_pin(self.settings, project, pinned)
                git(
                    path,
                    "push",
                    str(mirror_path(self.settings, project)),
                    f"{head}:refs/heads/{branch}",
                    timeout=60,
                )
                active.head_sha, active.checks = head, checks
                if not checks or any(check["exit_code"] != 0 for check in checks):
                    active.error = "Acceptance checks failed or missing"
                if checks and all(c["exit_code"] == 0 for c in checks):
                    verification.publish(self, db, active, project, current_run)
                elif verification.is_tester(active):
                    verification.suite_failed(
                        self, db, active, task, current_run.checks if current_run else project.checks
                    )
                else:
                    commands = current_run.checks if current_run else project.checks
                    repairable = repairs.eligible(active, task, checks, commands, base, head)
                    if repairable:
                        repairable = git(path, "merge-base", base, head) == base
                    repairs.after_checks(self, db, active, project, current_run, repairable=repairable)
        except Fenced:
            return  # A stale receiver cannot publish results or change its successor's task.
        except Exception as error:
            if isinstance(error, CleanupUnconfirmed):
                phase = "cleanup"
            diagnostic(directory, phase, generation, error)
            if phase == "publish" and isinstance(error, (GitError, OSError, subprocess.SubprocessError)):
                error = Unconfirmed("Cannot confirm private Git publication. Inspect the attempt branch")
            if isinstance(error, SQLAlchemyError):
                error = Unconfirmed("Database transaction interrupted. Inspect receipts before retry")
            observation = observe_checkout(self.settings, attempt_id, str(directory / "work"))
            with write(self.sessions) as db:
                try:
                    active, _ = self.assignment(db, attempt_id, generation)
                except Fenced:
                    return
                if active.workspace:
                    active.checkout = observation
                if phase == "baseline":
                    baseline.observed(db, active, "cancelled" if isinstance(error, Cancelled) else "failed")
                elif active.runtime == "agensh" and (
                    (directory / "acp").is_dir() or isinstance(error, AcpStartupError)
                ):
                    from .acp_telemetry import ingest

                    ingest(db, self.settings, active, finished=True)
                    if isinstance(error, AcpStartupError):
                        from .acp_dispatch import startup_refused
                        from .quota import did_not_start

                        if startup_refused(directory / "acp", active):
                            did_not_start(db, active)
                        else:
                            error = Unconfirmed("Cannot confirm ACP startup failure. Inspect the receipt")
                elif active.runtime in ("codex", "antigravity") and (directory / "agent.log").is_file():
                    self.capture_usage(db, active, directory / "agent.log", watch=watch, activity=activity)
                message = (
                    type(error).__name__
                    if isinstance(error, (OSError, subprocess.SubprocessError))
                    and not isinstance(error, TimeoutError)
                    else redact(error)
                )
                active.error = f"{phase}: {message}"
                if phase == "delivery":
                    from .models import Delivery

                    delivery = db.get(Delivery, active.id)
                    if delivery:
                        if delivery.state == "publishing" and (delivery.pull or isinstance(error, Cancelled)):
                            error = Unconfirmed(
                                "Delivery interrupted during publication. Inspect the private PR"
                            )
                            active.error = f"{phase}: {error}"
                        delivery.state = "unknown" if isinstance(error, Unconfirmed) else "blocked"
                        delivery.error = active.error
                if isinstance(error, Unconfirmed):
                    fence(db, active, active.error, phase)
                else:
                    self.finish(db, active, "cancelled" if isinstance(error, Cancelled) else "failed")

    def finish(self, db, row, result):
        index_evidence(db, row)
        row.slot, row.lease_until = None, None
        row.status, row.ended_at, row.heartbeat_at = result, time.time(), time.time()
        task = db.get(Task, row.task_id)
        task.status, task.version, task.updated_at = result, task.version + 1, time.time()
        audit(db, row.project_id, "session.end", "runner", {"status": result, "reason": row.error}, row.id)

    def run(self):
        lockfile = self.settings.data / "runner.lock"
        with maintenance.access(self.settings), lockfile.open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Another runner owns this data directory") from None
            try:
                while not self.stopping.is_set():
                    try:
                        self.recover()
                        break
                    except (DBAPIError, PoolTimeout) as exc:
                        logging.warning("Waiting for database during recovery (%s)", type(exc).__name__)
                        self.stopping.wait(2)
                # Keep supervision, cancellation and slot heartbeats responsive during cold stack starts.
                from .antigravity import REFRESH

                with ThreadPoolExecutor(max_workers=6, thread_name_prefix="control") as lifecycle:
                    controller = sampler = checker = capability = agy = github = None
                    next_sample = next_harness = next_agy = 0
                    while not self.stopping.is_set():
                        if completed(controller, "lifecycle"):
                            controller = lifecycle.submit(self.controls)
                        if completed(github, "GitHub delivery"):
                            github = lifecycle.submit(sync_github, self.sessions, self.settings)
                        if time.monotonic() >= next_sample and completed(sampler, "container sampling"):
                            sampler = lifecycle.submit(observe_containers, self.sessions)
                            next_sample = time.monotonic() + 8
                        if (time.monotonic() >= next_harness or self.refresh_harness.is_set()) and completed(
                            capability, "harness availability"
                        ):
                            capability = lifecycle.submit(self.observe_harness)
                            next_harness = time.monotonic() + 60
                        if time.monotonic() >= next_agy and completed(agy, "Antigravity availability"):
                            agy = lifecycle.submit(self.observe_antigravity)
                            next_agy = time.monotonic() + REFRESH
                        if completed(checker, "conflict check"):
                            checker = lifecycle.submit(check_next, self.sessions, self.settings)
                        try:
                            self.tick(controls=False)
                        except (DBAPIError, PoolTimeout) as exc:
                            logging.warning("Supervisor transaction interrupted (%s)", type(exc).__name__)
                        self.stopping.wait(1)
            finally:
                self.stopping.set()
                self.pool.shutdown(wait=True)
                self.engine.dispose()
