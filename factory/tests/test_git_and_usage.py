import json
import time

from conftest import dispatch, task
from sqlalchemy import select

from agensh_factory.db import connect
from agensh_factory.gitops import conflict_check, git, mirror_path
from agensh_factory.models import Attempt, Project, Usage
from agensh_factory.runner import Runner
from agensh_factory.telemetry import import_ledger, record, usage_report


def make_conflict(repository):
    git(repository, "checkout", "-b", "left")
    (repository / "README.md").write_text("left edit\n")
    git(repository, "commit", "-am", "Left change")
    git(repository, "checkout", "main")
    git(repository, "checkout", "-b", "right")
    (repository / "README.md").write_text("right edit\n")
    git(repository, "commit", "-am", "Right change")


def test_isolated_merge_tree_classifies_actual_conflicts(repository):
    make_conflict(repository)
    head, status = git(repository, "rev-parse", "HEAD"), git(repository, "status", "--porcelain")
    value = conflict_check(repository, "left", "right")
    assert value["status"] == "confirmed"
    assert value["files"] == ["README.md"]
    assert conflict_check(repository, "main", "right")["status"] == "clean"
    assert git(repository, "rev-parse", "HEAD") == head
    assert git(repository, "status", "--porcelain") == status


def test_git_api_and_conflict_staleness(client, project, settings):
    engine, sessions = connect(settings.database_url)
    with sessions() as db:
        repo = mirror_path(settings, db.get(Project, project["id"]))
    git(repo, "branch", "test-head", "main")
    path = f"/api/projects/{project['id']}"
    result = client.post(path + "/conflicts", json={"base": "main", "head": "test-head"})
    assert result.status_code == 202
    assert result.json()["status"] == "queued"
    from agensh_factory.conflict_jobs import advance

    advance(sessions, settings)
    assert client.get(path + "/conflicts").json()[0]["status"] == "clean"
    assert client.get(path + "/conflicts").json()[0]["stale"] is False
    git(repo, "branch", "-D", "test-head")
    assert client.get(path + "/conflicts").json()[0]["stale"] is True
    assert client.get(path + "/git").json()["commits"]
    assert client.get(path + "/diff", params={"base": "--bad", "head": "main"}).status_code == 422
    engine.dispose()


def test_ledger_replay_cache_final_and_missing_usage(settings, client, project, tmp_path):
    path = tmp_path / "usage.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {
                    "agent": "worker1",
                    "usage": {"input_tokens": 35, "cached_input_tokens": 25, "output_tokens": 4},
                },
                {"agent": "final-evaluation", "usage": {"input_tokens": 10, "output_tokens": 2}},
                {"agent": "worker2", "usage": None},
            ]
        )
        + "\n"
    )
    engine, sessions = connect(settings.database_url)
    with sessions.begin() as db:
        assert import_ledger(db, project["id"], path, "run-1-proxy-boot-1") == 3
    with sessions.begin() as db:
        assert import_ledger(db, project["id"], path, "run-1-proxy-boot-1") == 0
    report = client.get(f"/api/projects/{project['id']}/usage").json()
    assert report["budget_tokens"] == 39
    assert report["input_tokens"] == 45
    assert report["cached_tokens"] == 25
    assert report["requests"] == 3 and report["missing_usage"] == 1
    assert report["unattributed_requests"] == 3
    engine.dispose()


def test_budget_blocks_new_admission(client, project, settings):
    item = task(client, project)
    dispatch(client, project, item)
    engine, sessions = connect(settings.database_url)
    with sessions.begin() as db:
        record(
            db,
            project["id"],
            "budget-test",
            {"agent": "worker", "usage": {"input_tokens": 100, "output_tokens": 10}},
        )
    client.put("/api/system", json={"paused": False, "token_limit": 100})
    runner = Runner(settings)
    runner.tick()
    assert client.get(f"/api/projects/{project['id']}/attempts").json()[0]["status"] == "queued"
    runner.pool.shutdown()
    engine.dispose()


def test_failed_checks_cannot_be_accepted(client, project, settings):
    engine, sessions = connect(settings.database_url)
    with sessions.begin() as db:
        db.get(Project, project["id"]).checks = [["python3", "-c", "raise SystemExit(4)"]]
    item = task(client, project)
    attempt = dispatch(client, project, item).json()
    runner = Runner(settings)
    runner.tick()
    for future in runner.futures:
        future.result(timeout=15)
    row = client.get(f"/api/projects/{project['id']}/attempts").json()[0]
    assert row["status"] == "failed"
    assert row["checks"][0]["exit_code"] == 4
    assert (
        client.post(
            f"/api/projects/{project['id']}/attempts/{attempt['id']}/accept",
            json={"head_sha": row["head_sha"], "reason": "Must be refused"},
        ).status_code
        == 409
    )
    runner.pool.shutdown()
    engine.dispose()


def test_timestamp_precision(settings, project):
    engine, sessions = connect(settings.database_url)
    stamp = time.time()
    with sessions.begin() as db:
        record(db, project["id"], "precision-test", {"ts": stamp})
    with sessions() as db:
        row = db.scalar(select(Usage))
        assert abs(row.created_at - stamp) < 0.001
    engine.dispose()


def test_native_failure_preserves_missing_usage_coverage(settings, client, project, tmp_path):
    item = task(client, project)
    queued = dispatch(client, project, item).json()
    output = tmp_path / "failed-agent.log"
    output.write_text('Agent could not complete a turn\n["unexpected-json-array"]\n')
    runner = Runner(settings)
    with runner.sessions.begin() as db:
        runner.capture_usage(db, db.get(Attempt, queued["id"]), output)
    with runner.sessions() as db:
        result = usage_report(db, project["id"])
        assert result["missing_usage"] == 1
        assert result["measured_requests"] == 0
        assert result["unattributed_requests"] == 0
    runner.pool.shutdown()
