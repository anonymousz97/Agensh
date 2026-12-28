"""Exercise the real runner, scheduler and plan handoffs with a local CLI stand-in."""

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import task
from github_fixture import Sandbox
from repair_fixture import install
from test_delivery import base
from test_github_delivery import host as host
from test_github_delivery import refresh, start
from test_integration import detail, request, reviewer
from test_plans import proposal
from test_plans import request as plan_request
from test_runs import dispatch_run, drain
from test_verification import PASS
from test_verification import worker as worker

from agensh_factory.gitops import git, resolve
from agensh_factory.models import Delivery


@pytest.fixture
def agent(worker):
    binary = Path(install(worker.settings.data))
    program = binary.read_text().partition("prompt = sys.argv[-1]")[0]
    binary.write_text(
        program
        + f"""
import uuid
key = uuid.uuid4().hex
def event(kind, **fields):
    print(json.dumps(dict(type=kind, **fields)))
event('thread.started',thread_id=key)
event('turn.started')
if 'read-only' in sys.argv:
    event('item.completed',item=dict(type='command_execution', command='git diff',status='completed',exit_code=0))
    response={json.dumps(proposal())!r} if 'depends_on' in sys.argv[-1] else {PASS!r}
    event('item.completed',item=dict(type='agent_message',text=response))
else:
    Path(key+'.txt').write_text('public change')
event('turn.completed',usage=dict(input_tokens=11,cached_input_tokens=4,output_tokens=3))
"""
    )
    worker.settings = replace(worker.settings, codex_binary=str(binary))
    return worker


def step(worker):
    worker.tick()
    drain(worker)


@pytest.mark.parametrize("changed", ["account", "remote", "base"])
def test_drift_stops_agent_before_model_use(client, project, host, agent, repository, changed):
    run = start(client, project, agent, runtime="codex")
    queued = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    if changed == "account":
        host.login["id"] = 111
    if changed == "remote":
        git(repository, "remote", "set-url", "origin", "git@github.com:other/repo")
    if changed == "base":
        newer = git(host.root, "commit-tree", "main^{tree}", "-p", "main", "-m", "other")
        git(host.root, "update-ref", "refs/heads/main", newer)
    step(agent)
    row = detail(client, project, queued)
    assert row["status"] == "failed" and not row.get("native_session")
    assert row["error"] and "GitHub" in row["error"]
    assert not host.pushes and not host.pulls


@pytest.mark.parametrize("broken", [True, False])
def test_manual_github_run_checks_the_base_once_before_spending(
    client, project, agent, host, broken, monkeypatch
):
    from agensh_factory import isolated_ci

    actual = isolated_ci.run_suite
    timeline = []

    def record(runner, run, row, path, sha, *, base=False):
        timeline.append((base, (path.parent / "agent.log").is_file()))
        result = actual(runner, run, row, path, sha, base=base)
        if base and broken:
            result[0]["exit_code"] = 1
        return result

    with monkeypatch.context() as ci:
        ci.setattr(isolated_ci, "run_suite", record)
        run = start(client, project, agent, runtime="codex", workflow="manual")
        row = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
        step(agent)
    info = detail(client, project, row)
    if broken:
        assert timeline == [(True, False)]
        assert info["status"] == "failed" and not info["native_session"] and not host.pushes
    else:
        assert timeline == [(True, False), (False, True)]
        assert info["status"] == "review" and len(info["delivery"]["base_checks"]) == 1


def test_automatic_pr_needs_owner_after_merge(client, project, host, agent):
    peer = reviewer(client, project)
    run = start(client, project, agent, runtime="codex")
    item = task(client, project, title="Private assignment details")
    queued = dispatch_run(client, project, run, item).raise_for_status().json()
    step(agent)
    agent.tick()
    row = detail(client, project, queued)
    assert row["status"] == "review" and row["delivery"]["pull"] == 1, row.get("error") or row.get("delivery")
    assert "Private assignment" not in str(host.pulls)
    assert "Private assignment" not in git(host.root, "show", "-s", "--format=%B", row["head_sha"])
    host.green()
    host.merge()
    assert refresh(client, project, agent, row)["status"] == "review"
    request(peer, project, row, row["head_sha"]).raise_for_status()
    agent.tick()
    assert detail(client, project, row)["status"] == "accepted"


@pytest.mark.parametrize("workflow,docs", [("verified", False), ("adaptive", False), ("adaptive", True)])
def test_tester_policy_selects_the_only_publishable_attempt(client, project, agent, host, workflow, docs):
    if docs:
        binary = Path(agent.settings.codex_binary)
        binary.write_text(binary.read_text().replace("Path(key+'.txt')", "Path('README.md')"))
    run = start(client, project, agent, runtime="codex", workflow=workflow)
    item = task(client, project, agent={"role": "developer", "kind": "docs", "complexity": "simple"})
    queued = dispatch_run(client, project, run, item).raise_for_status().json()
    step(agent)
    author = detail(client, project, queued)
    if not docs:
        assert author["status"] == "tested" and not host.pulls
        step(agent)
    agent.tick()
    [final] = [row for row in client.get(base(project) + "/attempts").json() if row["status"] == "review"]
    assert (final["id"] == queued["id"]) == docs
    assert bool(final["independent_qa"]) == (not docs)
    assert len(host.pulls) == len(host.pushes) == 1
    assert host.pulls[1]["head"]["ref"] == final["branch"]


@pytest.mark.parametrize("workflow", ["integrated", "parallel"])
def test_one_pr_per_verified_plan(client, project, host, agent, workflow):
    peer = reviewer(client, project)
    run = start(client, project, agent, runtime="codex", workflow=workflow)
    root = base(project)
    plan = client.post(root + "/plans", json=plan_request(run)).raise_for_status().json()
    url = root + "/plans/" + plan["id"]
    step(agent)
    ready = client.get(url).json()
    assert ready["steps"], ready
    body = {k: ready[k] for k in ("proposal_id", "steps", "summary")}
    client.post(url + "/approve", json=body).raise_for_status()
    for _ in range(6):
        step(agent)
        assert not host.pushes and not host.pulls
    staged = client.get(url).json()["items"][1:]
    assert [i["status"] for i in staged] == ["staged", "staged", "review"], staged
    rows = [detail(client, project, {"id": s["attempt_id"]}) for s in staged]
    assert all(r["flow"]["verdict"] == "pass" and r["agent_role"] == "tester" for r in rows)
    final = rows[-1]
    assert final["delivery"]["external"]["commits"] >= 3
    request(peer, project, final, final["head_sha"]).raise_for_status()
    agent.tick()
    assert len(host.pushes) == len(host.pulls) == 1
    assert "Independent Tester passed" in host.pulls[1]["body"]
    host.green()
    merged = host.merge()
    with agent.sessions.begin() as db:
        early = db.get(Delivery, rows[0]["id"])
        checks = early.base_checks
        early.base_checks = []
    assert refresh(client, project, agent, final)["status"] == "review"
    assert client.get(root + "/progress").json()["accepted"] == 0
    with agent.sessions.begin() as db:
        db.get(Delivery, rows[0]["id"]).base_checks = checks
    assert refresh(client, project, agent, final)["status"] == "accepted"
    assert client.get(url).json()["state"] == "completed"
    for row in rows:
        current = detail(client, project, row)
        assert current["task_accepted"] and current["review"]["integration_id"] == final["id"]
        assert current["delivery"]["receipt"]["merge_sha"] == merged
        assert current["delivery"]["external"]["url"].endswith("/pull/1")
        proposal = client.post(
            root + "/lessons",
            json=dict(
                attempt_id=row["id"],
                head_sha=row["head_sha"],
                check_index=0,
                observation="Verified all planned features together in one revision.",
            ),
        )
        assert proposal.status_code == (200 if row["id"] == final["id"] else 409), proposal.text


def test_revision_waits_for_confirmed_close(client, project, agent, host):
    peer = reviewer(client, project)
    run = start(client, project, agent, runtime="codex")
    queued = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    step(agent)
    agent.tick()
    row = detail(client, project, queued)
    assert row["delivery"]["pull"] == 1
    child = (
        client.post(
            base(project) + "/attempts/" + row["id"] + "/reject",
            json=dict(head_sha=row["head_sha"], reason="Please cover one more case", revision=True),
        )
        .raise_for_status()
        .json()
    )
    host.lose = "PATCH"
    step(agent)
    revised = detail(client, project, child)
    assert revised["status"] == "review", revised.get("error")
    assert revised["delivery"]["external"]["approval_before_push"]
    request(peer, project, child, revised["head_sha"]).raise_for_status()
    agent.tick()
    assert len(host.pulls) == 1
    assert "previous" in detail(client, project, child)["delivery"]["error"]
    assert refresh(client, project, agent, row)["delivery"]["external"]["state"] == "closed"
    assert refresh(client, project, agent, revised)["delivery"]["pull"] == 2
    assert resolve(host.root, revised["head_sha"] + "^") == row["head_sha"]


@pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="requires Docker CI image")
def test_real_docker_repair_only_publishes_final_revision(client, project, worker, repository):
    from test_gitea_repairs import suite

    worker.settings = replace(worker.settings, codex_binary=install(worker.settings.data))
    client.put(base(project) + "/checks", json={"checks": suite(3)}).raise_for_status()
    with Sandbox(repository).install(docker=True) as host:
        peer = reviewer(client, project)
        run = start(client, project, worker, runtime="codex")
        dispatch_run(client, project, run, task(client, project)).raise_for_status()
        for _ in range(3):
            worker.tick()
            [future] = worker.futures
            future.result(timeout=180)
            assert not host.pushes and not host.pulls
        attempts = client.get(base(project) + "/attempts").json()
        assert [a["status"] for a in attempts] == ["review", "failed", "failed"]
        row = detail(client, project, attempts[0])
        assert row["delivery"]["external"]["commits"] == 3
        request(peer, project, row, row["head_sha"]).raise_for_status()
        worker.tick()
        assert len(host.pulls) == len(host.pushes) == 1
        assert git(host.root, "show", row["head_sha"] + ":implementation.txt") == "3"
