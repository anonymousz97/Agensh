"""Disposable browser-test deployment; never uses the operator's real factory data."""

import json
import os
import signal
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import HTTPException
from github_fixture import Sandbox
from pwdlib import PasswordHash
from repair_fixture import install

from agensh_factory.api import create_app
from agensh_factory.auth import create_account
from agensh_factory.config import Settings
from agensh_factory.db import migrate, write
from agensh_factory.gitops import create_mirror, git
from agensh_factory.leases import claim, fence, free_slot
from agensh_factory.models import Attempt, Event, Project, Run, Task, identifier
from agensh_factory.recovery import recover_attempt
from agensh_factory.runner import Runner


def history_fixtures(app, settings, repo):
    """Fixture-only writes: never registered by the production application."""
    histories = {}
    with app.state.sessions.begin() as db:
        create_account(db, settings, "alice", "browser-member-only-123")
        create_account(db, settings, "member", "browser-member-only-123")

    conflict_repos = {}

    @app.post("/__test__/tester-handoff")
    def tester_handoff(
        interruption: Literal[
            "queued",
            "claimed",
            "failed",
            "session-failed",
            "session-cancelled",
            "recovered",
            "session-question",
        ]
        | None = None,
        verdict: Literal["pass", "inconclusive"] | None = None,
    ):
        from agensh_factory import questions, verification
        from agensh_factory.agents import resolve_agent, routing_context

        path = repo.parent / ("tester-" + identifier())
        attempt_id = identifier()
        branch = "factory/" + attempt_id
        git(repo.parent, "clone", "-q", str(repo), str(path))
        base = git(path, "rev-parse", "HEAD")
        git(path, "checkout", "-qb", branch)
        (path / "README.md").write_text("Developer changes for Tester\n")
        git(path, "add", "README.md")
        git(
            path,
            "-c",
            "user.name=Browser",
            "-c",
            "user.email=browser@localhost",
            "commit",
            "-qm",
            "Candidate",
        )
        head = git(path, "rev-parse", "HEAD")
        git(path, "checkout", "-q", "main")
        with write(app.state.sessions) as db:
            checks = [["python3", "-V"]]
            project = Project(name="Tester handoff", repository=str(path), checks=checks)
            db.add(project)
            db.flush()
            create_mirror(settings, project)
            run, paused, failed_run = [
                Run(
                    project_id=project.id,
                    name=f"Verification ({state})",
                    runtime="codex",
                    workflow="verified",
                    checks=checks,
                    state=state,
                    desired_state=state,
                )
                for state in ("running", "paused", "failed")
            ]
            db.add_all([run, paused, failed_run])
            db.flush()
            role, profile = resolve_agent(
                routing_context(db, project.id), {"role": "developer"}, run, "codex"
            )
            for title, status, scope in (
                ("Blocked Tester", "tested", run),
                ("Paused Tester run", "tested", paused),
                ("Failed Tester run", "tested", failed_run),
                ("Rejected delivery", "rejected", run),
                ("Failed Developer", "failed", run),
            ):
                task = Task(
                    project_id=project.id,
                    title=title,
                    criteria="Checks pass",
                    status="failed",
                    version=4,
                    agent={"role": "developer"},
                )
                db.add(task)
                db.flush()
                db.add(
                    Attempt(
                        id=attempt_id if title == "Blocked Tester" else identifier(),
                        task_id=task.id,
                        project_id=project.id,
                        run_id=scope.id,
                        runtime="codex",
                        status=status,
                        independent_qa=True,
                        requested_by=settings.username,
                        request_version=1,
                        idempotency_key="browser-tester-handoff",
                        agent_role=role,
                        agent_profile=profile,
                        base_sha=base,
                        head_sha=head if status != "failed" else None,
                        branch=branch if title == "Blocked Tester" else None,
                        checks=[dict(command=checks[0], exit_code=0, head_sha=head, output="Passed")]
                        if status != "failed"
                        else [],
                        error="Verification handoff blocked: The assigned model is disabled in Factory"
                        if status == "tested"
                        else None,
                        ended_at=time.time(),
                    )
                )
            if interruption:
                db.flush()
                author = db.get(Attempt, attempt_id)
                author.error = None
                tester = verification.review(db, settings, author, settings.username, "qa:" + author.id)
                # Persist the interruption in this transaction without launching the CLI.
                if interruption != "queued":
                    slot = free_slot(db, settings.max_workers)
                    assert slot is not None and claim(db, tester, slot)
                    if interruption == "recovered":
                        fence(db, tester, "Runner interrupted")
                        recover_attempt(db, settings, tester.id, "Confirmed no receiver process", True)
                        return {"project": project.id, "attempt": tester.id, "head": head}
                    tester.received_at = time.time()
                    tester.slot, tester.lease_until = None, None
                if interruption.startswith("session-"):
                    tester.native_session = "tester-" + tester.id
                    if verdict:
                        tester.flow = {**tester.flow, "verdict": verdict}
                failed = interruption in ("failed", "session-failed")
                tester.cancel_requested = interruption == "queued"
                tester.error = "workspace: OSError" if failed else "The assigned model is disabled in Factory"
                tester.status, tester.ended_at = "failed" if failed else "cancelled", time.time()
                task = db.get(Task, author.task_id)
                if interruption == "session-question":
                    tester.status = questions.store(db, task, tester, "Which case should I verify?")
                    tester.error = None
                task.status, task.version = tester.status, task.version + 1
                attempt_id = tester.id
            return {"project": project.id, "attempt": attempt_id, "head": head}

    @app.post("/__test__/plan-reply/{attempt_id}")
    def plan_reply(attempt_id: str, reply: dict):
        from agensh_factory.evidence import index
        from agensh_factory.plans import receive

        with write(app.state.sessions) as db:
            row = db.get(Attempt, attempt_id)
            task = db.get(Task, row.task_id) if row else None
            run = db.get(Run, row.run_id) if row else None
            if not (
                row
                and row.status == "queued"
                and task
                and (task.plan_id or "question" in reply)
                and run
                and run.state in ("draft", "paused")
            ):
                raise HTTPException(409, "Expected a queued plan fixture on an inactive run")
            # The worker cannot claim this attempt or its follow-up. Feed a
            # deterministic reply through the production persistence path.
            run.state = run.desired_state = "paused"
            row.status = task.status = "running"
            task.version += 1
            index(db, row, agent_text=json.dumps(reply))
            state = receive(db, row)
            Runner.finish(None, db, row, state)
            return {"status": state}

    @app.post("/__test__/conflict-project")
    def conflict_project(multi: bool = False):
        path = repo.parent / ("conflict-" + identifier())
        path.mkdir()
        git(path, "init", "-q", "-b", "main")
        git(path, "config", "user.name", "Browser")
        git(path, "config", "user.email", "browser@localhost")
        (path / "README.md").write_text("base\n")
        git(path, "add", ".")
        git(path, "commit", "-qm", "Common ancestor")
        branches = ("left", "right", "third") if multi else ("left", "right")
        for branch in branches:
            git(path, "checkout", "-qb", branch, "main")
            (path / "README.md").write_text(branch + "\n")
            git(path, "commit", "-qam", branch)
        with app.state.sessions.begin() as db:
            project = Project(name="Conflict demo", repository=str(path), checks=[["python3", "-V"]])
            db.add(project)
            db.flush()
            mirror = create_mirror(settings, project)
            conflict_repos[project.id] = (path, mirror)
            if multi:
                from agensh_factory import parallel
                from agensh_factory.models import WorkPlan

                run = Run(
                    project_id=project.id,
                    name="Merge history",
                    runtime="codex",
                    workflow="parallel",
                    checks=project.checks,
                    state="stopped",
                    desired_state="stopped",
                )
                db.add(run)
                db.flush()
                plan = WorkPlan(
                    project_id=project.id,
                    run_id=run.id,
                    goal="Combine changes",
                    created_by="operator",
                    approved_by="operator",
                    state="running",
                    request_key=identifier(),
                )
                db.add(plan)
                db.flush()
                task = Task(
                    project_id=project.id,
                    title="Combine independent branches",
                    status="failed",
                    criteria="Preserve each change",
                    plan_id=plan.id,
                    plan_step=4,
                )
                db.add(task)
                db.flush()
                inputs = [dict(head_sha=git(path, "rev-parse", b)) for b in branches]
                row = Attempt(
                    project_id=project.id,
                    run_id=run.id,
                    task_id=task.id,
                    runtime="codex",
                    idempotency_key=identifier(),
                    status="failed",
                )
                db.add(row)
                db.flush()
                issues = []
                parallel.merge(path, dict(**inputs[0], incoming=inputs[1:]), issues)
                parallel.record(db, row, issues[0])
                return {"id": project.id, "attempt": row.id}
            return {"id": project.id}

    @app.post("/__test__/conflict-repair/{pid}")
    def repair(pid: str):
        if pid not in conflict_repos:
            raise HTTPException(404, "Unknown fixture")
        path, mirror = conflict_repos[pid]
        from agensh_factory.gitops import GitError

        try:
            git(path, "merge", "--no-commit", "left")
        except GitError:
            if not git(path, "ls-files", "--unmerged"):
                raise
        (path / "README.md").write_text("left\nright\n")
        git(path, "commit", "-qam", "Resolve fixture conflict")
        git(path, "push", str(mirror), "right")
        return {"sha": git(path, "rev-parse", "HEAD")}

    @app.post("/__test__/git-project")
    def git_project():
        path = repo.parent / ("git-" + identifier())
        path.mkdir()
        git(path, "init", "-q", "-b", "main")
        git(path, "config", "user.name", "Browser")
        git(path, "config", "user.email", "browser@localhost")
        (path / "README.md").write_text("Original\n")
        git(path, "add", ".")
        git(path, "commit", "-qm", "Graph origin")
        origin = git(path, "rev-parse", "HEAD")
        for i in range(45):
            git(path, "commit", "--allow-empty", "-qm", "Step " + str(i))
        git(path, "checkout", "-qb", "feature")
        (path / "feature.txt").write_text("Feature from the side branch\n")
        git(path, "add", ".")
        git(path, "commit", "-qm", "Side branch")
        feature = git(path, "rev-parse", "HEAD")
        git(path, "checkout", "main")
        git(path, "commit", "--allow-empty", "-qm", "Main diverged")
        base = git(path, "rev-parse", "HEAD")
        git(path, "merge", "--no-ff", "-qm", "Merge to release", "feature")
        head = git(path, "rev-parse", "HEAD")
        for i in range(42):
            git(path, "branch", f"topic/{i:02d}", origin)
        with app.state.sessions.begin() as db:
            project = Project(name="Merge history", repository=str(path), checks=[["python3", "-V"]])
            db.add(project)
            db.flush()
            create_mirror(settings, project)
            return {"id": project.id, "base": base, "head": head, "feature": feature}

    @app.post("/__test__/metered-project")
    def metered(zero: bool = False, recent: bool = False):
        from agensh_factory.models import SessionTrace, SessionTurn, UsageFeed
        from agensh_factory.pricing import publish
        from agensh_factory.telemetry import record

        with app.state.sessions.begin() as db:
            p = Project(name="Zero usage" if zero else "Metered project", repository=str(repo), checks=[])
            db.add(p)
            db.flush()
            create_mirror(settings, p)
            if zero:
                record(
                    db,
                    p.id,
                    "reported-zero",
                    {
                        "agent": "idle",
                        "usage": {"input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0},
                    },
                )
                return {"project": p.id}
            run = Run(
                project_id=p.id,
                name="Budget test",
                runtime="agensh",
                checks=[["python3", "-V"]],
                state="paused",
                desired_state="paused",
                token_limit=1000000,
                reason="tokens",
            )
            db.add(run)
            t = Task(project_id=p.id, title="Measured task", criteria="usage")
            db.add(t)
            db.flush()
            row = Attempt(
                project_id=p.id,
                task_id=t.id,
                generation="generation-1",
                run_id=run.id,
                runtime="agensh",
                status="failed",
                idempotency_key="sample-key",
            )
            db.add(row)
            db.flush()
            db.add(
                SessionTrace(
                    attempt_id=row.id,
                    generation=row.generation,
                    last_seq=30,
                    closed_at=time.time(),
                    stop_reason="completed",
                )
            )
            db.flush()
            db.add(
                SessionTurn(
                    attempt_id=row.id,
                    number=1,
                    started_at=time.time() - 7200,
                    ended_at=time.time() - 7100,
                    tool_calls=8,
                    stop="end_turn",
                )
            )
            if recent:
                from agensh_factory.models import Allocation

                db.add(Allocation(project_id=p.id, token_limit=120_000))
                record(
                    db,
                    p.id,
                    "hot",
                    {
                        "agent": "agensh/codex",
                        "model": "gpt-6.3-astra",
                        "usage": {
                            "input_tokens": 90000,
                            "cached_input_tokens": 70000,
                            "output_tokens": 10000,
                        },
                    },
                    row.id,
                )
                db.add(
                    Event(
                        project_id=p.id,
                        attempt_id=row.id,
                        kind="acp.optimization.warning",
                        actor="agensh",
                        detail={"seq": 30, "turn": 1, "status": "repeated_action"},
                    )
                )
                return {"project": p.id, "attempt": row.id}
            for seq in range(1, 31):
                db.add(
                    Event(
                        project_id=p.id,
                        attempt_id=row.id,
                        kind="acp.tool.end",
                        actor="agensh",
                        detail={"seq": seq, "turn": 1, "status": "completed"},
                    )
                )
            publish(
                db,
                model=p.id,
                provider="codex",
                version="test-price",
                currency="USD",
                effective_at=0,
                input_rate="2",
                read_rate="0.5",
                write_rate="3",
                output_rate="6",
            )
            record(
                db,
                p.id,
                "priced",
                {
                    "agent": "agensh/codex",
                    "model": p.id,
                    "ts": time.time() - 7200,
                    "usage": {
                        "input_tokens": 1000000,
                        "cached_input_tokens": 300000,
                        "cache_creation_input_tokens": 100000,
                        "output_tokens": 100000,
                    },
                },
                row.id,
            )
            record(
                db,
                p.id,
                "evaluation",
                {
                    "agent": "final-evaluation",
                    "ts": time.time() - 1200,
                    "usage": {"input_tokens": 21, "output_tokens": 4},
                },
            )
            record(db, p.id, "missing", {"agent": "legacy", "usage": None})
            db.add(
                UsageFeed(project_id=p.id, source_id="legacy", state="rotated", snapshot={"state": "reset"})
            )
            return {"project": p.id, "attempt": row.id, "run": run.id}

    @app.post("/__test__/paged-project")
    def paged_project():
        with app.state.sessions.begin() as db:
            project = Project(name="Paged project", repository=str(repo), checks=[["python3", "-V"]])
            db.add(project)
            db.flush()
            create_mirror(settings, project)
            rows = []
            runs = []
            for n in range(112):
                row = Task(
                    project_id=project.id,
                    title=f"Task number {n}",
                    criteria="Test out-of-page dependencies",
                    status="done" if n == 0 else "backlog",
                    created_at=1700000000 + n,
                )
                run = Run(
                    project_id=project.id,
                    name=f"Run number {n}",
                    runtime="checks",
                    checks=[],
                    state="stopped",
                    desired_state="stopped",
                    created_at=1700000000 + n,
                )
                db.add_all(
                    [
                        row,
                        run,
                        Event(
                            project_id=project.id,
                            kind=f"activity.{n}",
                            actor="fixture",
                            created_at=1700000000 + n,
                        ),
                    ]
                )
                rows.append(row)
                runs.append(run)
            db.flush()
            rows[-1].dependencies = [rows[0].id]
            rows[-2].dependencies = [rows[-3].id]
            sha = git(repo, "rev-parse", "HEAD")
            for index, state, result in [
                (0, "done", "accepted"),
                (-3, "failed", "failed"),
                (-4, "review", "review"),
                # A legacy, slotless unknown would intentionally stop this shared runner.
                (-5, "blocked", "failed"),
            ]:
                rows[index].status = state
                if not index:
                    rows[index].accepted_attempt_id = rows[index].id
                db.add(
                    Attempt(
                        id=rows[index].id,
                        project_id=project.id,
                        task_id=rows[index].id,
                        runtime="checks",
                        run_id=runs[0].id,
                        status=result,
                        head_sha=sha,
                        base_sha=sha,
                        idempotency_key=f"page-test-{index}",
                        review={"actor": "operator", "head_sha": sha} if index == 0 else None,
                        checks=[
                            {
                                "head_sha": "b" * 40 if state == "review" else sha,
                                "command": ["python3", "-V"],
                                "exit_code": int(state == "failed"),
                                "output": "Python version",
                            }
                        ]
                        if state != "blocked"
                        else [],
                    )
                )
            return {"project": project.id, "old_run": runs[0].id, "old_task": rows[0].id}

    @app.post("/__test__/affected-ci")
    def affected_source():
        """A small Agensh-shaped checkout, separate from the shared source fixture."""
        from agensh_factory.affected_ci import MARKERS

        path = repo.parent / ("affected-" + identifier())
        git(repo.parent, "clone", "-q", "--no-local", str(repo), str(path))
        git(path, "config", "user.name", "Browser fixture")
        git(path, "config", "user.email", "browser@localhost")
        for marker in MARKERS:
            (path / marker).parent.mkdir(parents=True, exist_ok=True)
            (path / marker).touch()
        (path / ".gitignore").write_text("__pycache__/\n")
        commands = []
        for directory, pattern in (
            ("core/scripts", "test_affected_checks.py"),
            ("skills/tests", "test_*.py"),
        ):
            (path / directory).mkdir(parents=True, exist_ok=True)
            (path / directory / pattern.replace("*", "scope")).write_text(
                "import unittest\nclass Suite(unittest.TestCase):\n    def test_case(self): pass\n"
            )
            commands.append(["python3", "-m", "unittest", "discover", "-s", directory, "-p", pattern])
        git(path, "add", ".")
        git(path, "commit", "-qm", "Agensh fixture")
        with write(app.state.sessions) as db:
            project = Project(name="Affected CI", repository=str(path), checks=commands)
            db.add(project)
            db.flush()
            create_mirror(settings, project)
        (path / "skills/infra/cli.py").write_text("# new flag  \n")
        git(path, "commit", "-qam", "CLI update")
        return {"id": project.id, "sha": git(path, "rev-parse", "HEAD")}

    @app.post("/__test__/new-source-commit")
    def advance_source(fail: bool = False):
        prefix = "FAIL-CI " if fail else ""
        (repo / "README.md").write_text(f"{prefix}Additional revision {time.time_ns()}\n")
        git(repo, "commit", "-qam", "Browser sync revision")
        return {"sha": git(repo, "rev-parse", "HEAD")}

    @app.post("/__test__/artifact-project")
    def artifact_project(unsafe: bool = False):
        path = repo.parent / ("artifact-" + identifier())
        git(repo.parent, "clone", "-q", str(repo), str(path))
        with write(app.state.sessions) as db:
            project = Project(name="Artifact preview", repository=str(path), checks=[["python3", "-V"]])
            db.add(project)
            db.flush()
            create_mirror(settings, project)
            project_id = project.id
        (path / "demo.html").write_text(
            '<img src="/__test__/unexpected"><script>document.title = "unsafe"</script>\n'
        )
        if unsafe:
            (path / ".env.local").write_text("NEVER-EXPOSE\n")
        git(path, "add", "-f", ".")
        git(path, "-c", "user.name=Browser", "-c", "user.email=browser@localhost", "commit", "-qm", "Demo")
        return {"id": project_id, "sha": git(path, "rev-parse", "HEAD")}

    @app.post("/__test__/session-history")
    def seed_history():
        with app.state.sessions.begin() as db:
            projects = [
                Project(name=name, repository=str(repo), checks=[])
                for name in ("Sessions history A", "Sessions history B")
            ]
            db.add_all(projects)
            db.flush()
            for project in projects:
                create_mirror(settings, project)
            runs = [
                Run(project_id=projects[0].id, name=name, runtime="checks", checks=[])
                for name in ("History run A", "History run B", "Empty history run")
            ]
            tasks = [
                Task(project_id=project.id, title=f"History task {index}", criteria="Fixture only")
                for index, project in enumerate(projects)
            ]
            db.add_all([*runs, *tasks])
            db.flush()
            old_active = None
            for project, task, run_id, count in (
                (projects[0], tasks[0], runs[0].id, 125),
                (projects[0], tasks[0], runs[1].id, 3),
                (projects[0], tasks[0], None, 2),
                (projects[1], tasks[1], None, 4),
            ):
                for index in range(count):
                    row = Attempt(
                        project_id=project.id,
                        task_id=task.id,
                        run_id=run_id,
                        idempotency_key=f"history-{run_id}-{index}",
                        runtime="checks",
                        status="running" if run_id == runs[0].id and index == 0 else "failed",
                        # Ties exercise the API's id ordering as well as timestamps.
                        created_at=1700000000 + index // 10,
                        started_at=1700000000,
                        heartbeat_at=time.time(),
                    )
                    db.add(row)
                    if row.status == "running":
                        row.slot = free_slot(db, settings.max_workers)
                        assert row.slot is not None
                        row.lease_until = time.time() + 120
                        row.generation = identifier()
                        old_active = row
            db.flush()
            value = {
                "project_id": projects[0].id,
                "other_project_id": projects[1].id,
                "run_id": runs[0].id,
                "other_run_id": runs[1].id,
                "empty_run_id": runs[2].id,
                "old_active_id": old_active.id,
            }
            histories[projects[0].id] = (tasks[0].id, runs[0].id, old_active.id)
            return value

    def release_lease(db, attempt_id):
        row = db.get(Attempt, attempt_id)
        if row.status == "running":
            row.status, row.ended_at = "failed", time.time()
            row.slot = row.lease_until = None

    @app.delete("/__test__/session-history/{project_id}")
    def release_history(project_id: str):
        with app.state.sessions.begin() as db:
            release_lease(db, histories.pop(project_id)[2])
        return {"ok": True}

    @app.post("/__test__/session-history/{project_id}/advance")
    def advance_history(project_id: str):
        if project_id not in histories:
            raise HTTPException(404, "No browser fixture")
        task_id, run_id, old_active_id = histories[project_id]
        with app.state.sessions.begin() as db:
            release_lease(db, old_active_id)
            # More than one new page must not displace the previously loaded tail.
            db.add_all(
                Attempt(
                    project_id=project_id,
                    task_id=task_id,
                    run_id=run_id,
                    idempotency_key=f"new-history-{index}",
                    runtime="checks",
                    status="failed",
                    created_at=1800000000 + index // 10,
                )
                for index in range(60)
            )
        return {"ok": True}


def stop_on_disconnect(server):
    # Playwright starts this server in a separate process group. If the runner
    # dies before teardown, its end of the stdin pipe still closes.
    try:
        while os.read(0, 4096):
            pass
    except OSError:
        pass  # A socket reset also means the supervisor is gone.
    server.should_exit = True


with tempfile.TemporaryDirectory(prefix="agensh-browser-") as directory, ExitStack() as stack:
    root = Path(directory).resolve()
    repo = root / "fixture"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Browser fixture")
    git(repo, "config", "user.email", "browser@localhost")
    (repo / "README.md").write_text("Browser fixture only\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Browser fixture baseline")
    data = root / "state"
    data.mkdir()
    settings = Settings(
        data=data,
        database_url=f"sqlite:///{data / 'test.db'}",
        repository_root=root,
        username="operator",
        password_hash=PasswordHash.recommended().hash("browser-tests-only-123"),
        signing_key="browser-fixture-session-key-not-production",
        timeout=10,
        codex_binary=(
            os.getenv("FACTORY_CODEX_BINARY", "codex")
            if os.getenv("FACTORY_LIVE_CODEX") == "1"
            else install(root)
        ),
        agy_binary=os.getenv("FACTORY_AGY_BINARY", "agy") if os.getenv("FACTORY_TEST_AGY") == "1" else "",
        mgy_binary=os.getenv("FACTORY_MGY_BINARY", "mgy"),
    )
    migrate(settings.database_url)
    github_source = root / "github-source"
    git(root, "clone", "--no-local", "--", str(repo), str(github_source))
    git(github_source, "remote", "remove", "origin")
    git(github_source, "config", "user.name", "Browser fixture")
    git(github_source, "config", "user.email", "browser@localhost")
    github = stack.enter_context(
        Sandbox(github_source).install(docker=os.getenv("FACTORY_TEST_GITEA") == "1")
    )
    if os.environ.get("FACTORY_TEST_GITEA") == "1":
        from forge import disposable_forge

        forge = stack.enter_context(disposable_forge())
        forge.source(data, forge.provision("team-owner"), "sample")
    runner = Runner(settings)
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    try:
        app = create_app(settings)
        history_fixtures(app, settings, repo)

        if os.getenv("FACTORY_LIVE_CODEX") != "1":

            @app.post("/__test__/routing")
            def routing_fixture(enabled: bool):
                marker = Path(settings.codex_binary).with_suffix(".routing")
                if enabled:
                    marker.touch()
                else:
                    marker.unlink(missing_ok=True)
                runner.observe_harness()
                return {"ok": True}

        @app.post("/__test__/github-change")
        def github_change():
            if github.pulls:
                git(github_source, "fetch", "--no-tags", str(github.root), "main")
                git(github_source, "merge", "--ff-only", "FETCH_HEAD")
            (github_source / "README.md").write_text(f"Review this revision {len(github.pulls) + 1}\n")
            git(github_source, "commit", "-qam", "Additional revision")
            return {"sha": git(github_source, "rev-parse", "HEAD")}

        @app.post("/__test__/github-merge")
        def github_merge(squash: bool = False):
            number = len(github.pulls)
            github.green(number)
            github.statuses = [dict(id=17, context="optional-preview", state="failure")]
            return {"sha": github.merge(number, squash=squash)}

        # Uvicorn replays SIGTERM after serving. Let the outer ExitStack remove disposable resources.
        signal.signal(signal.SIGTERM, lambda *_: None)
        config = uvicorn.Config(
            app, host="127.0.0.1", port=int(os.environ.get("FACTORY_E2E_PORT", "8790")), log_level="warning"
        )
        server = uvicorn.Server(config)
        if os.environ.get("FACTORY_E2E_WATCH_STDIN") == "1":
            threading.Thread(target=stop_on_disconnect, args=(server,), daemon=True).start()
        server.run()
    finally:
        runner.stopping.set()
        thread.join(timeout=25)
        if not thread.is_alive() and os.environ.get("FACTORY_TEST_GITEA") == "1":
            from sqlalchemy import select

            from agensh_factory.stack import shutdown

            with runner.sessions() as db:
                services = list(db.scalars(select(Run).where(Run.delivery == "gitea")))
            for service in services:
                shutdown(settings, service, purge=True)
            runner.engine.dispose()
