"""Billable opt-in. Exercise the real worker from one goal through a two-owner Gitea review."""

import json
import os
import time

import pytest
from process_host import Host
from sqlalchemy import select
from test_delivery import base, service
from test_integration import detail, request, reviewer

from agensh_factory import stack
from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Attempt, Delivery, Project, Run, Task

pytestmark = pytest.mark.skipif(
    os.getenv("FACTORY_LIVE_CODEX") != "1" or os.getenv("FACTORY_TEST_GITEA") != "1",
    reason="Requires a real Codex account and disposable Gitea",
)

GOAL = """Read README.md. Implement two independent Python utilities in this tiny repository.
Plan exactly two independent developer steps, each with its own standard-library unittest file.
Use no dependencies between them. The Factory will provide independent verification and the
final integration step. Use only Python's standard library. Preserve README.md, never commit.
- units.py and test_units.py: seconds(minutes) returns minutes * 60 for any integer.
- labels.py and test_labels.py: label(count) returns 'one' for integer 1, 'many' for all other integers.
Inputs are always integers. These four new files are the whole requested change.
Run the relevant tests without writing bytecode. No new configuration, tooling or network use."""

# The same checks run on the clean base, independent tips and the combined checkout.
CHECK = """from pathlib import Path
import unittest
assert Path("README.md").read_text().strip() == "baseline"
for name in ("units", "labels"):
    if not Path(name + ".py").exists():
        continue
    tests = unittest.defaultTestLoader.discover(".", pattern="test_" + name + ".py")
    assert tests.countTestCases() and unittest.TextTestRunner().run(tests).wasSuccessful()
    for n in range(-2, 10):
        if name == "units":
            from units import seconds
            assert seconds(n) == n * 60
        else:
            from labels import label
            assert label(n) == ("one" if n == 1 else "many")
"""


def wait_for_plan(client, uri, worker, *, proposal):
    deadline = time.monotonic() + (360 if proposal else 1800)
    last = []
    while time.monotonic() < deadline:
        assert worker.poll() is None
        plan = client.get(uri).raise_for_status().json()
        states = [step["status"] for step in plan["items"]]
        if states != last:
            print("Plan", plan["id"][:8], states, flush=True)
            last = states
        assert not plan["blocked_reason"] and not set(states) & {
            "question",
            "unknown",
            "failed",
            "rejected",
            "cancelled",
        }
        if (proposal and plan["state"] == "review") or (not proposal and states[-1] == "review"):
            return plan
        time.sleep(1)
    pytest.fail(f"Timed out waiting for the real plan, latest states {last}")


def check_staging(db, settings, plan, project, run, original, final):
    mirror = mirror_path(settings, db.get(Project, project["id"]))
    assert resolve(mirror, "main") == original
    assert [step["status"] for step in plan["items"]] == ["planned", "staged", "staged", "review"]
    assert list(db.scalars(select(Delivery.pull).where(Delivery.pull.is_not(None)))) == [
        final["delivery"]["pull"]
    ]
    authors = []
    sessions = {db.get(Attempt, plan["proposal_id"]).native_session}
    for step in plan["items"][1:]:
        qa = db.get(Attempt, step["attempt_id"])
        author = db.get(Attempt, qa.flow["source_id"])
        assert qa.flow["verdict"] == "pass" and author.status == "tested"
        assert qa.head_sha == author.head_sha
        assert db.get(Task, step["id"]).accepted_attempt_id is None
        for row in (author, qa):
            assert row.run_id == run["id"] and row.agent_profile["model"] == run["model"]
            assert row.checks and all(c["source"] == "docker" and c["exit_code"] == 0 for c in row.checks)
            sessions.add(row.native_session)
        authors.append(author)
    assert None not in sessions and len(sessions) == 7
    roots = authors[:2]
    assert max(a.started_at for a in roots) < min(a.ended_at for a in roots)
    assert len({a.head_sha for a in roots}) == 2
    sha = final["head_sha"]
    for root in roots:
        assert git(mirror, "merge-base", root.head_sha, sha) == root.head_sha
    assert set(git(mirror, "diff", "--name-only", original, sha).splitlines()) == {
        "labels.py",
        "test_labels.py",
        "test_units.py",
        "units.py",
    }
    return mirror


def test_single_goal_parallel_codex_through_one_owner_review(client, settings, repository):
    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("One billable exercise on disposable SQLite")
    original = resolve(repository, "HEAD")
    project = (
        client.post(
            "/api/projects",
            json=dict(
                name="Parallel verification",
                require_pr=True,
                repository=str(repository),
                checks=[["python3", "-B", "-c", CHECK]],
            ),
        )
        .raise_for_status()
        .json()
    )
    peer = reviewer(client, project)
    root = base(project)
    host = Host(settings)
    if endpoint := os.environ.get("FACTORY_CI_DOCKER_HOST"):
        host.env["FACTORY_CI_DOCKER_HOST"] = endpoint
    with (
        service(
            client,
            project,
            settings,
            runtime="codex",
            workflow="parallel",
            auto_recover=True,
            model="gpt-6.2-sol",
            timeout=300,
            duration=2700,
            workers=2,
        ) as (runner, run),
        host.worker() as worker,
    ):
        submitted = dict(
            goal=GOAL, run_id=run["id"], expected_base_sha=original, idempotency_key="parallel-codex-plan"
        )
        plan = client.post(root + "/plans", json=submitted).raise_for_status().json()
        uri = root + "/plans/" + plan["id"]
        draft = wait_for_plan(client, uri, worker, proposal=True)
        assert [s["depends_on"] for s in draft["steps"]] == [[], []]
        approval = {key: draft[key] for key in ("proposal_id", "summary", "steps")}
        client.post(uri + "/approve", json=dict(**approval, combine_leaves=True)).raise_for_status()
        plan = wait_for_plan(client, uri, worker, proposal=False)
        final = detail(peer, project, {"id": plan["items"][-1]["attempt_id"]})
        with runner.sessions() as db:
            server = db.get(Run, run["id"])
            mirror = check_staging(db, settings, plan, project, run, original, final)
        sha = final["head_sha"]
        assert request(client, project, final, sha).status_code == 409
        assert request(peer, project, final, sha).status_code == 202
        for _ in range(120):
            current = client.get(uri).raise_for_status().json()
            if current["state"] == "completed":
                break
            time.sleep(1)
        assert current["state"] == "completed"
        assert all(i["status"] == "done" for i in current["items"][1:])
        with stack.connect(settings, server) as repo:
            assert repo.head("main") == sha == resolve(mirror, "main")
            assert repo.get("/pulls/" + str(final["delivery"]["pull"]))["merged"] is True
        assert resolve(repository, "HEAD") == original and not git(repository, "status", "--porcelain")
        report = client.get(root + "/autonomy", params={"run_id": run["id"]}).raise_for_status().json()
        [goal] = report["goals"]
        assert goal["autonomous"] and goal["steps"] == 3 and goal["outcome"] == "accepted"
        assert goal["testers"] >= 3 and goal["tokens"] > 0
        fields = ("id", "outcome", "attempts", "testers", "auto_fixes", "questions", "tokens", "cached")
        print(json.dumps(dict(head=sha, **{key: goal[key] for key in fields})), flush=True)
