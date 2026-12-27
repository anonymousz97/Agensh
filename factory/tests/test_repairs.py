"""Real HTTP, database, Git and runner checks with a deterministic, non-billable agent."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from conftest import dispatch, task
from process_host import until
from repair_fixture import checks, install
from sqlalchemy import select
from test_agents import configure
from test_auth import member
from test_plans import open_run, proposed
from test_runs import dispatch_run

from agensh_factory.db import write
from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Attempt, Project, Run, Task
from agensh_factory.runner import Runner


@pytest.fixture
def worker(settings, repository):
    (repository / ".gitignore").write_text("check-leftover.tmp\n")
    git(repository, "add", ".gitignore")
    git(repository, "commit", "-qm", "Ignore test intermediates")
    runner = Runner(replace(settings, codex_binary=install(settings.data)))
    yield runner
    runner.pool.shutdown()
    runner.engine.dispose()


@pytest.fixture
def target(client, repository, worker):
    project = (
        client.post(
            "/api/projects",
            json={"name": "Repair integration", "repository": str(repository), "checks": checks()},
        )
        .raise_for_status()
        .json()
    )
    return project, "/api/projects/" + project["id"]


def tick(worker):
    worker.tick()
    for future in list(worker.futures):
        future.result(timeout=25)


def history(client, root, item):
    attempts = client.get(root + "/attempts", params={"limit": 100}).raise_for_status().json()
    return [row for row in reversed(attempts) if row["task_id"] == item["id"]]


def direct(client, worker, project, item):
    worker.observe_harness()
    tick(worker)
    return dispatch(client, project, item, runtime="codex").raise_for_status().json()


def approval(client, root, row):
    return client.post(
        root + "/attempts/" + row["id"] + "/accept",
        json={"head_sha": row["head_sha"], "reason": "Reviewed pinned integration evidence"},
    )


def test_model_disabled_during_acp_attempt_preserves_failed_checks(client, target, worker, tmp_path):
    project, root = target
    release = tmp_path / "allow-check-to-finish"
    suite = checks()
    suite[1][2] = (
        "import time\nfrom pathlib import Path\n"
        "print('Check started', flush=True)\n"
        f"while not Path({str(release)!r}).exists(): time.sleep(0.02)\n" + suite[1][2]
    )
    client.put(root + "/checks", json={"checks": suite}).raise_for_status()
    run = open_run(client, project, runtime="agensh", model="fixture-primary", timeout=15)
    with write(worker.sessions) as db:
        db.get(Run, run["id"]).preflight = {"harness_version": "codex-cli 0.180.0"}
    item = task(client, project)
    first = dispatch_run(client, project, run, item).raise_for_status().json()
    path = worker.settings.data / "attempts" / first["id"] / "check-1.log"
    worker.tick()
    try:
        until(lambda: path.is_file() and "Check started" in path.read_text(), timeout=12)
        configure(client, disabled_models=["fixture-primary"]).raise_for_status()
    finally:
        release.touch()
    for future in worker.futures:
        future.result(timeout=20)
    tick(worker)
    tick(worker)
    [failed] = history(client, root, item)
    assert failed["id"] == first["id"] and failed["status"] == "failed"
    assert failed["native_session"] == "fixture-acp-thread"
    assert failed["head_sha"] and [check["exit_code"] for check in failed["checks"]] == [0, 1]
    assert all(check["head_sha"] == failed["head_sha"] for check in failed["checks"])
    manifest = client.get(f"{root}/attempts/{first['id']}/evidence").raise_for_status().json()
    assert all(check["state"] == "available" for check in manifest["checks"])
    events = client.get(root + "/events").raise_for_status().json()
    assert sum(event["kind"] == "attempt.granted" for event in events) == 1
    assert any(event["kind"] == "repair.skipped" and "disabled" in str(event["detail"]) for event in events)
    assert client.get(root + "/usage").json()["budget_tokens"] == 14


@pytest.mark.parametrize("when", ["queued", "claimed"])
def test_model_disabled_before_repair_launch(client, target, worker, monkeypatch, when):
    project, root = target
    item = task(client, project, agent={"model": "fixture-primary"})
    direct(client, worker, project, item)
    tick(worker)
    first, queued = history(client, root, item)
    assert queued["status"] == "queued" and queued["agent_profile"] == first["agent_profile"]

    def disable():
        configure(client, disabled_models=["fixture-primary"]).raise_for_status()

    if when == "queued":
        disable()
    else:
        from agensh_factory import runner

        command = runner.direct_command

        def disable_before_launch(*args):
            disable()
            return command(*args)

        monkeypatch.setattr(runner, "direct_command", disable_before_launch)

    tick(worker)
    tick(worker)
    previous, cancelled = history(client, root, item)
    assert previous == first
    assert cancelled["status"] == "cancelled" and "model is disabled" in cancelled["error"]
    assert (cancelled["generation"] is None) == (when == "queued")
    assert cancelled["native_session"] is None
    assert client.get(root + "/usage").json()["budget_tokens"] == 14


@pytest.mark.parametrize("planned", [False, True])
def test_model_lock_keeps_repair_answer_pending(client, target, worker, planned):
    project, root = target
    configure(client, project, profiles={"main": {"model": "fixture-primary"}}).raise_for_status()
    if planned:
        _, plan_path, proposal = proposed(client, project)
        proposal["steps"] = proposal["steps"][:1]
        plan = client.post(plan_path + "/approve", json=proposal).raise_for_status().json()
        item = plan["items"][1]
    else:
        item = task(client, project)
        direct(client, worker, project, item)
    for _ in range(4):
        tick(worker)
    rows = history(client, root, item)
    assert [row["status"] for row in rows] == ["failed", "failed", "question"]
    pinned = rows[-1]
    details = root + "/attempts/" + pinned["id"] + "/repair-question"
    answer = plan_path + "/answers" if planned else details
    body = {"attempt_id": pinned["id"], "answer": "Use the existing implementation and finish"}
    configure(client, disabled_models=["fixture-primary"]).raise_for_status()
    assert "model is disabled" in client.get(details).json()["blocked"]
    assert client.post(answer, json=body).status_code == 409
    assert len(history(client, root, item)) == 3
    assert client.get("/api/pending-plan-questions").json()["questions"][0]["attempt_id"] == pinned["id"]
    assert client.get(root + "/usage").json()["budget_tokens"] == 42

    configure(client, version=1, disabled_models=[]).raise_for_status()
    client.post(answer, json=body).raise_for_status()
    client.post(answer, json=body).raise_for_status()
    tick(worker)
    tick(worker)
    rows = history(client, root, item)
    assert len(rows) == 4
    continued = rows[-1]
    assert continued["status"] == "review" and continued["repair"]["head_sha"] == pinned["head_sha"]
    assert continued["agent_profile"] == pinned["agent_profile"]


@pytest.mark.parametrize("required", [2, 3])
def test_automatic_rounds_preserve_git_and_stop_at_review(client, target, worker, repository, required):
    project, root = target
    original = resolve(repository, "HEAD")
    client.put(root + "/checks", json={"checks": checks(required)}).raise_for_status()
    item = task(client, project)
    dependent = task(client, project, dependencies=[item["id"]])
    first = direct(client, worker, project, item)
    tick(worker)
    # An idle restart sees a durable outbox row and never replays its predecessor.
    worker.recover()
    worker.observe_harness()
    for _ in range(required):
        tick(worker)
    rows = history(client, root, item)
    assert [row["status"] for row in rows] == ["failed"] * (required - 1) + ["review"]
    assert rows[0]["id"] == first["id"]
    assert len({row["generation"] for row in rows}) == required
    assert all(row["base_sha"] == original for row in rows)
    for index, (old, new) in enumerate(zip(rows[:-1], rows[1:], strict=True), 1):
        assert new["repair"]["round"] == index and new["repair"]["previous_id"] == old["id"]
        assert new["repair"]["head_sha"] == old["head_sha"]
        assert new["agent_profile"] == old["agent_profile"]
        with worker.sessions() as db:
            mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        assert git(mirror, "rev-parse", new["head_sha"] + "^") == old["head_sha"]
    for row in rows:
        assert len(row["checks"]) == 2 and all(c["head_sha"] == row["head_sha"] for c in row["checks"])
    assert approval(client, root, rows[0]).status_code == 409
    assert client.get(root + "/progress").json()["accepted"] == 0
    assert dispatch(client, project, dependent).status_code == 409
    assert client.get(root + "/usage").json()["budget_tokens"] == 14 * required
    alerts = [e for e in client.get(root + "/events").json() if e["kind"] == "optimization.repeated_failure"]
    assert len(alerts) == required - 2
    if alerts:
        assert alerts[0]["attempt_id"] == rows[1]["id"]
        assert alerts[0]["detail"] == {"status": "repeated_failure", "checks": [2]}
    assert client.get("/api/pending-plan-questions").json()["questions"] == []
    approval(client, root, rows[-1]).raise_for_status()
    assert dispatch(client, project, dependent).status_code == 202
    assert resolve(repository, "HEAD") == original and not (repository / "implementation.txt").exists()


@pytest.mark.parametrize("planned", [False, True])
def test_exhaustion_scoped_answer_and_single_continuation(client, target, worker, planned):
    project, root = target
    if planned:
        _, plan_path, proposal = proposed(client, project)
        proposal["steps"] = [
            dict(title="Implement", description="Update code", criteria="Run checks", depends_on=[]),
            dict(
                title="Follow up", description="Follow implementation", criteria="Run checks", depends_on=[1]
            ),
        ]
        plan = client.post(plan_path + "/approve", json=proposal).raise_for_status().json()
        item = plan["items"][1]
    else:
        item = task(client, project)
        direct(client, worker, project, item)
    for _ in range(5):
        tick(worker)
    rows = history(client, root, item)
    assert [row["status"] for row in rows] == ["failed", "failed", "question"]
    pinned = rows[-1]
    assert client.get(root + "/usage").json()["budget_tokens"] == 42
    feed = "/api/pending-plan-questions"
    [question] = client.get(feed).json()["questions"]
    assert question["attempt_id"] == pinned["id"] and question["kind"] == "repair"
    assert bool(question["plan_id"]) == planned
    assert "Acceptance failure" not in str(question) and "head_sha" not in question
    assert not worker.futures
    details = root + "/attempts/" + pinned["id"] + "/repair-question"
    peer = member(client)
    grant = root + "/members/alice"
    body = {"attempt_id": pinned["id"], "answer": "Use the existing implementation and finish"}
    for role in ("viewer", "operator"):
        client.put(grant, json={"role": role}).raise_for_status()
        response = peer.get(details)
        assert response.status_code == (403 if role == "viewer" else 200)
    assert response.json()["failures"][0]["position"] == 2
    assert "Acceptance failure" in response.text and "fixture-secret-for-tests-123" not in response.text
    assert peer.get(details.replace(project["id"], "0" * 32)).status_code == 403
    client.put(grant, json={"role": "viewer"}).raise_for_status()
    assert peer.post(details, json=body).status_code == 403
    client.put(grant, json={"role": "operator"}).raise_for_status()
    assert peer.post(details, json={**body, "attempt_id": rows[0]["id"]}).status_code == 409

    def answer(attempt):
        return (peer if attempt else client).post(details, json=body).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(answer, (0, 1))) == [202, 409]
    assert client.get(feed).json()["questions"] == []
    assert peer.get(details).status_code == 409
    tick(worker)
    tick(worker)
    rows = history(client, root, item)
    assert len(rows) == 4 and rows[-1]["status"] == "review"
    assert rows[-1]["repair"]["continued"] and rows[-1]["repair"]["head_sha"] == pinned["head_sha"]
    assert client.get(root + "/usage").json()["budget_tokens"] == 56
    events = client.get(root + "/events").json()
    assert sum(e["kind"] == "repair.question" for e in events) == 1
    assert sum(e["kind"] == "repair.answered" for e in events) == 1
    assert body["answer"] not in str(events) and "fixture-secret-for-tests-123" not in str(events)
    if planned:
        assert client.get(plan_path).json()["items"][2]["status"] == "backlog"
        approval(client, root, rows[-1]).raise_for_status()
        tick(worker)
        assert client.get(plan_path).json()["items"][2]["status"] != "backlog"


@pytest.mark.parametrize(
    "reason", ["provider", "timeout", "infrastructure", "baseline", "checks", "no_change"]
)
def test_do_not_retry_other_failure_classes(client, target, worker, reason):
    project, root = target
    if reason != "provider":
        code = {
            "timeout": "import time; time.sleep(7)",
            "infrastructure": "raise SystemExit(125)",
            "baseline": "raise SystemExit(1)",
            "checks": "raise SystemExit(1)",
            "no_change": "raise SystemExit(1)",
        }[reason]
        client.put(root + "/checks", json={"checks": [["python3", "-c", code]]}).raise_for_status()
    if reason == "baseline":
        from test_agents import configure

        configure(client, project, profiles={"main": {"baseline_checks": True}}).raise_for_status()
    item = task(
        client,
        project,
        description={"provider": "Simulate provider failure", "no_change": "Complete without changes"}.get(
            reason, ""
        ),
    )
    if reason == "checks":
        dispatch(client, project, item).raise_for_status()
    else:
        direct(client, worker, project, item)
    for _ in range(3):
        tick(worker)
    [attempt] = history(client, root, item)
    assert attempt["status"] == "failed" and attempt["repair"] is None
    assert client.get("/api/pending-plan-questions").json()["questions"] == []


@pytest.mark.parametrize("fence", ["stop", "pause", "budget", "revoked", "base", "policy", "restore"])
def test_continuation_respects_lifecycle_and_stale_evidence(client, target, worker, fence):
    project, root = target
    item = task(client, project)
    peer = member(client)
    client.put(root + "/members/alice", json={"role": "operator"}).raise_for_status()
    run = None
    if fence in ("stop", "pause", "budget"):
        run = open_run(client, project)
        dispatch_run(peer, project, run, item).raise_for_status()
    else:
        direct(peer, worker, project, item)
    tick(worker)
    first, queued = history(client, root, item)
    assert queued["status"] == "queued"
    with write(worker.sessions) as db:
        if fence in ("stop", "pause", "budget"):
            model = db.get(Run, run["id"])
            if fence == "budget":
                model.token_limit = 14
            else:
                model.desired_state = {"stop": "stopped", "pause": "paused"}[fence]
        elif fence == "base":
            mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
            git(mirror, "update-ref", "refs/heads/main", first["head_sha"], first["base_sha"])
        elif fence == "policy":
            db.get(Project, project["id"]).checks = [["python3", "-V"]]
        elif fence == "restore":
            from agensh_factory.restore_state import hold

            hold(
                db,
                worker.settings,
                {
                    "id": "archive",
                    "projects": {
                        project["id"]: {
                            "base": "main",
                            "head": first["base_sha"],
                        }
                    },
                },
            )
    if fence == "revoked":
        client.delete(root + "/members/alice").raise_for_status()
    if fence == "restore":
        with worker.sessions() as db:
            assert db.get(Attempt, queued["id"]).status == "unknown"
    else:
        tick(worker)
        tick(worker)
        rows = history(client, root, item)
        expected = {
            "stop": "cancelled",
            "pause": "queued",
            "budget": "queued",
            "revoked": "cancelled",
            "base": "failed",
            "policy": "failed",
        }
        assert len(rows) == 2 and rows[-1]["status"] == expected[fence]
        assert client.get(root + "/usage").json()["budget_tokens"] == 14
    with worker.sessions() as db:
        assert not list(db.scalars(select(Attempt).where(Attempt.slot.is_not(None))))
        assert db.get(Task, item["id"]).accepted_attempt_id is None


@pytest.mark.parametrize("case", ["head_only", "identical_code", "base_failed", "closure_unknown"])
def test_gitea_requires_confirmed_base_head_and_failed_pr_closure(client, target, worker, monkeypatch, case):
    from contextlib import nullcontext

    from agensh_factory import delivery, forge_policy, isolated_ci, stack

    project, root = target
    run = open_run(client, project, delivery="gitea")
    item = task(client, project, description="Retain identical code" if case == "identical_code" else "")
    dispatch_run(client, project, run, item).raise_for_status()
    with worker.sessions() as db:
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
    state, statuses = {}, {}
    counter = iter(range(1, 10))

    class Forge:
        def head(self, branch):
            return resolve(mirror, branch)

        def push(self, repository, head, branch):
            assert self.head(branch) == head

        def get(self, path):
            return state[int(path.split("/")[-1])].copy()

        def request(self, method, path, *, data):
            assert method == "PATCH" and data == {"state": "closed"}
            if case == "closure_unknown":
                raise OSError("Transport interrupted")
            state[int(path.split("/")[-1])]["state"] = "closed"

    def open_pull(repo, base, branch, title, body):
        number = next(counter)
        state[number] = dict(
            state="open", merged=False, head={"sha": repo.head(branch), "ref": branch}, base={"ref": base}
        )
        return number

    def suite(runner, run, row, path, sha, *, base=False):
        failed = case == "base_failed" if base else int(git(path, "show", sha + ":implementation.txt")) < 2
        if case == "identical_code" and not base:
            failed = row.repair is None
        return [
            dict(command=command, head_sha=sha, exit_code=int(failed), output="Acceptance failure")
            for command in run.checks
        ]

    monkeypatch.setattr(stack, "connect", lambda *_: nullcontext(Forge()))
    monkeypatch.setattr(isolated_ci, "run_suite", suite)
    monkeypatch.setattr(delivery, "issue", lambda *_: 1)
    monkeypatch.setattr(forge_policy, "verify_protection", lambda *_: None)
    monkeypatch.setattr(forge_policy, "open_pull", open_pull)
    monkeypatch.setattr(forge_policy, "ready", lambda repo, pull, *_: repo.get(f"/pulls/{pull}"))
    monkeypatch.setattr(
        forge_policy, "status", lambda _, sha, context, status: statuses.update({(sha, context): status})
    )
    for _ in range(3):
        worker.tick(controls=False)
        for future in list(worker.futures):
            future.result(timeout=25)
    rows = history(client, root, item)
    first = rows[0]
    assert approval(client, root, first).status_code == 409
    assert statuses[first["head_sha"], forge_policy.HEAD] == "failure"
    if case in ("head_only", "identical_code"):
        assert [row["status"] for row in rows] == ["failed", "review"]
        assert rows[1]["head_sha"] != first["head_sha"]
        assert state[1]["state"] == "closed" and state[2]["state"] == "open"
        assert statuses[rows[1]["head_sha"], forge_policy.REVIEW] == "pending"
    elif case == "base_failed":
        assert [row["status"] for row in rows] == ["failed"]
        assert statuses[first["head_sha"], forge_policy.BASE] == "failure"
    else:
        assert [row["status"] for row in rows] == ["unknown"]
        assert state[1]["state"] == "open"


@pytest.mark.parametrize("outcome", ["operator_failed", "stale", "backup_restore"])
def test_question_cannot_replay_or_restart_the_chain(client, target, worker, tmp_path, outcome):
    project, root = target
    client.put(root + "/checks", json={"checks": checks(5)}).raise_for_status()
    item = task(client, project)
    direct(client, worker, project, item)
    for _ in range(4):
        tick(worker)
    rows = history(client, root, item)
    pinned = rows[-1]
    assert pinned["status"] == "question"
    for row in rows:
        log = worker.settings.data / "attempts" / row["id"] / "check-1.log"
        assert "fixture-secret-for-tests-123" not in log.read_text()
    path = root + "/attempts/" + pinned["id"]
    body = {"attempt_id": pinned["id"], "answer": "Use the existing implementation and finish"}
    if outcome == "operator_failed":
        for _ in range(2):
            client.post(path + "/repair-question", json=body).raise_for_status()
        for _ in range(3):
            tick(worker)
        rows = history(client, root, item)
        assert len(rows) == 4 and rows[-1]["status"] == "failed"
        assert client.get("/api/pending-plan-questions").json()["questions"] == []
    elif outcome == "stale":
        client.put(root + "/checks", json={"checks": [["python3", "-V"]]}).raise_for_status()
        assert client.get(path + "/repair-question").json()["blocked"]
        assert client.post(path + "/repair-question", json=body).status_code == 409
        client.post(path + "/cancel", json={}).raise_for_status()
        assert client.post(path + "/repair-question", json=body).status_code == 409
        assert history(client, root, item)[-1]["status"] == "cancelled"
    else:
        from agensh_factory.backup import backup, verify
        from agensh_factory.db import connect, migrate
        from agensh_factory.restore import restore

        archive = tmp_path / "repair-backup"
        backup(worker.settings, worker.sessions, archive)
        assert verify(archive)["schema"] == "0027"
        assert "fixture-secret-for-tests-123" not in (archive / "artifacts.jsonl").read_text()
        destination = tmp_path / "restored"
        destination.mkdir()
        settings = replace(
            worker.settings, data=destination, database_url=f"sqlite:///{destination}/factory.db"
        )
        migrate(settings.database_url)
        engine, sessions = connect(settings.database_url)
        try:
            restore(settings, sessions, archive)
            with sessions() as db:
                restored = db.get(Attempt, pinned["id"])
                assert restored.status == "cancelled" and restored.repair == pinned["repair"]
                assert (
                    resolve(mirror_path(settings, db.get(Project, project["id"])), restored.branch)
                    == pinned["head_sha"]
                )
                assert db.get(Task, item["id"]).status == "cancelled"
        finally:
            engine.dispose()


def test_upgrade_preserves_old_failures_without_queueing(client, target, worker):
    from alembic import command
    from alembic.config import Config

    project, root = target
    item = task(client, project)
    old = dispatch(client, project, item).raise_for_status().json()
    with write(worker.sessions) as db:
        row = db.get(Attempt, old["id"])
        row.status, row.runtime = "failed", "codex"
        row.agent_profile = {"permissions": "workspace-write"}
        row.head_sha, row.base_sha = "a" * 40, "b" * 40
        row.checks = [dict(command=checks()[0], exit_code=1, head_sha=row.head_sha)]
        db.get(Task, item["id"]).status = "failed"
    from agensh_factory.db import migrate

    config = Config()
    config.set_main_option(
        "script_location", str(worker.settings.agensh_root / "factory/src/agensh_factory/migrations")
    )
    config.set_main_option("sqlalchemy.url", worker.settings.database_url.replace("%", "%%"))
    command.downgrade(config, "0024")
    migrate(worker.settings.database_url)
    tick(worker)
    [row] = history(client, root, item)
    assert row["status"] == "failed" and row["repair"] is None


def test_diagnostics_keep_multiple_failures_and_omit_credentials(monkeypatch):
    from agensh_factory.evidence import compact_check_excerpt

    secret = "unlabelled-secret-value-for-test"
    monkeypatch.setenv("EXAMPLE_PASSWORD", secret)
    lines = []
    for index in range(7):
        lines += ["irrelevant output " * 80, f"AssertionError: fixture mismatch number {index}"]
    output = compact_check_excerpt("\n".join([secret, *lines, "Authorization: Bearer token-fixture-only"]))
    for index in range(7):
        assert f"fixture mismatch number {index}" in output
    assert secret not in output and "token-fixture-only" not in output and len(output) <= 4000
