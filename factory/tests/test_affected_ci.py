"""Affected CI is advisory. Only configured commands can produce acceptance receipts."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from github_fixture import Sandbox
from test_auth import member
from test_delivery import base, execute, sync
from test_github_delivery import start
from test_runs import create_run, latest

from agensh_factory import affected_ci
from agensh_factory.gitops import git, resolve
from agensh_factory.models import Event
from agensh_factory.runner import Runner

PLANNER = ["python3", "-m", "unittest", "discover", "-s", "core/scripts", "-p", "test_affected_checks.py"]
SKILLS = ["python3", "-m", "unittest", "discover", "-s", "skills/tests", "-p", "test_*.py"]


@pytest.fixture
def runner(settings):
    worker = Runner(settings)
    yield worker
    worker.pool.shutdown()
    worker.engine.dispose()


def write(repo, name, content):
    path = repo / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(content)


@pytest.fixture
def agensh(client, repository):
    for marker in (
        "factory/pyproject.toml",
        "core/mini-router/package.json",
        "tasks/software_factory/skill_pack.py",
        "skills/infra/cli.py",
    ):
        write(repository, marker, "")
    write(repository, ".gitignore", "__pycache__/\n")
    # A source checkout may carry any planner. Only the installed selector is trusted.
    write(
        repository,
        "core/scripts/affected_checks.py",
        "from pathlib import Path\nPath(__file__).with_name('injected').touch()\nraise RuntimeError()\n",
    )
    unit = "import unittest\nclass Suite(unittest.TestCase):\n    def test_suite(self): self.assertTrue({})\n"
    write(repository, "core/scripts/test_affected_checks.py", unit.format("False"))
    write(repository, "skills/tests/test_skills.py", unit.format("True"))
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "fixture")
    return (
        client.post(
            "/api/projects",
            json=dict(name="Fixture", repository=str(repository), checks=[PLANNER, SKILLS], affected_ci=True),
        )
        .raise_for_status()
        .json()
    )


def request_sync(client, project, repository, name="skills/infra/cli.py", content="# changed\n"):
    start = resolve(repository, "HEAD")
    write(repository, name, content)
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "candidate")
    request = dict(base_sha=start, source_sha=resolve(repository, "HEAD"), idempotency_key="affected-1")
    row = client.post(base(project) + "/sync", json=request).raise_for_status().json()
    return base(project) + "/attempts/" + row["id"], request


def test_affected_ci_is_explicit_owner_only_and_pinned_per_run(client, project, settings):
    path = "/api/projects/" + project["id"]
    assert project["affected_ci"] is False
    original = create_run(client, project)
    peer = member(client)
    client.put(path + "/members/alice", json={"role": "operator"}).raise_for_status()
    policy = dict(checks=project["checks"], affected_ci=True)
    assert peer.put(path + "/checks", json=policy).status_code == 403
    assert client.put(path + "/checks", json={**policy, "affected_ci": "yes"}).status_code == 422
    assert client.put(path + "/checks", json=policy).json()["affected_ci"] is True
    assert latest(client, project, original)["affected_ci"] is False
    current = create_run(peer, project)
    assert current["affected_ci"] is True
    assert client.post(path + "/runs", json={"name": "override", "affected_ci": False}).status_code == 422
    # Legacy clients may still update checks without setting this flag.
    assert client.put(path + "/checks", json={"checks": project["checks"]}).json()["affected_ci"] is True
    client.put(path + "/checks", json={**policy, "affected_ci": False}).raise_for_status()
    assert latest(client, project, current)["affected_ci"] is True
    with client.app.state.sessions() as db:
        events = db.query(Event).filter_by(project_id=project["id"], kind="project.affected_ci_updated")
        assert {event.detail["enabled"] for event in events} == {True, False}

    config = Config()
    config.set_main_option(
        "script_location", str(settings.agensh_root / "factory/src/agensh_factory/migrations")
    )
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    with pytest.raises(RuntimeError, match="Affected CI"):
        command.downgrade(config, "0029")


def test_local_feedback_precedes_remaining_checks_and_cannot_replace_them(
    client, repository, agensh, runner, monkeypatch
):
    url, request = request_sync(client, agensh, repository)
    order = []
    process = runner.process

    def record(attempt_id, arguments, path, phase, generation, **kwargs):
        order.append((phase, arguments))
        if phase == "check-0":
            state = client.get(url).raise_for_status().json()
            assert state["status"] == "running" and state["checks"] == []
            assert state["affected_ci"]["results"] == [{"number": 2, "exit_code": 0}]
        return process(attempt_id, arguments, path, phase, generation, **kwargs)

    monkeypatch.setattr(runner, "process", record)
    execute(runner)
    row = client.get(url).raise_for_status().json()
    assert order == [("check-1", SKILLS), ("check-0", PLANNER)]
    assert row["status"] == "failed"
    assert [item["command"] for item in row["checks"]] == [PLANNER, SKILLS]
    assert [item["exit_code"] for item in row["checks"]] == [1, 0]
    report = row["affected_ci"]
    assert report["groups"] == ["diff", "skills"]
    assert report["reasons"] == ["skills"]
    assert report["prioritized"] == [2] and report["diff_check"] == "passed"
    assert report["base_sha"] == request["base_sha"] == row["base_sha"]
    assert report["head_sha"] == request["source_sha"] == row["head_sha"]
    assert report["generation"] == row["generation"]
    assert not list(runner.settings.data.rglob("injected"))
    assert client.get(base(agensh) + "/attempts").json()[0]["affected_ci"] is None
    assert (
        client.post(url + "/accept", json={"head_sha": row["head_sha"], "reason": "No bypass"}).status_code
        == 409
    )
    assert client.post(base(agensh) + "/sync", json=request).json()["id"] == row["id"]


def test_advisory_failure_does_not_block_checks_or_disclose_paths(client, repository, agensh, runner):
    path = base(agensh)
    commands = [["python3", "-c", "print('owner only')"], SKILLS]
    client.put(path + "/checks", json={"checks": commands}).raise_for_status()
    url, _ = request_sync(client, agensh, repository, "docs/private.md", "sensitive text  \n")
    execute(runner)
    row = client.get(url).json()
    assert row["status"] == "review" and len(row["checks"]) == 2
    report = row["affected_ci"]
    assert report["groups"] == ["diff"] and report["diff_check"] == "failed"
    assert report["prioritized"] == []
    assert "private.md" not in str(report) and "sensitive" not in str(report)
    viewer = member(client)
    assert viewer.get(url).status_code == 403
    client.put(path + "/members/alice", json={"role": "viewer"}).raise_for_status()
    detail = viewer.get(url).raise_for_status()
    assert detail.json()["affected_ci"] == report
    assert "owner only" not in detail.text
    client.delete(path + "/members/alice").raise_for_status()
    assert viewer.get(url).status_code == 403


@pytest.mark.parametrize("enabled", [False, True])
def test_other_projects_keep_configured_checks(client, project, repository, runner, enabled):
    if enabled:
        client.put(
            base(project) + "/checks", json=dict(checks=project["checks"], affected_ci=True)
        ).raise_for_status()
    url, _ = request_sync(client, project, repository, "README.md")
    execute(runner)
    row = client.get(url).json()
    assert row["status"] == "review" and len(row["checks"]) == 1
    if enabled:
        assert row["affected_ci"]["mode"] == "unsupported"
        assert row["affected_ci"]["groups"] == []
    else:
        assert row["affected_ci"] is None


def test_missing_selector_keeps_the_suite(client, agensh, repository, runner, tmp_path):
    runner.settings = replace(runner.settings, agensh_root=tmp_path / "missing")
    url, _ = request_sync(client, agensh, repository)
    execute(runner)
    row = client.get(url).json()
    assert row["status"] == "failed" and len(row["checks"]) == 2
    assert row["affected_ci"]["mode"] == "unavailable"
    assert row["affected_ci"]["diff_check"] == "unknown"


def test_broken_worker_selector_is_not_a_gate(client, agensh, repository, runner, monkeypatch):
    def broken(*args):
        raise RuntimeError("private worker installation detail")

    monkeypatch.setattr(affected_ci, "load_core", broken)
    url, _ = request_sync(client, agensh, repository)
    execute(runner)
    row = client.get(url).json()
    assert len(row["checks"]) == 2 and row["status"] == "failed"
    assert row["affected_ci"]["mode"] == "unavailable"
    assert "private worker" not in str(row["affected_ci"])


@pytest.mark.parametrize("protected", [False, True])
def test_pr_requires_every_base_and_head_receipt_and_independent_review(
    client, agensh, repository, runner, protected
):
    with Sandbox(repository).install() as host:
        run = start(client, agensh, runner)
        if protected:
            write(repository, "AGENTS.md", "owner\n")
        write(repository, "skills/infra/cli.py", "# changed\n")
        git(repository, "add", ".")
        git(repository, "commit", "-qm", "head")
        queued = sync(client, agensh, run)
        execute(runner)
        url = base(agensh) + "/attempts/" + queued["id"]
        row = client.get(url).raise_for_status().json()
        assert row["status"] == "review", row["error"]
        report = row["affected_ci"]
        assert report["mode"] == ("full" if protected else "targeted")
        assert report["prioritized"] == [] and report["results"] == []
        assert ("protected" in report["reasons"]) is protected
        assert row["delivery"]["protected_paths"] == (["AGENTS.md"] if protected else [])
        for checks, sha in [
            (row["checks"], row["head_sha"]),
            (row["delivery"]["base_checks"], row["base_sha"]),
        ]:
            assert len(checks) == 2
            assert all(item["source"] == "docker" and item["head_sha"] == sha for item in checks)
        assert (
            client.post(
                url + "/accept",
                json={"head_sha": row["head_sha"], "reason": "No bypass", "confirm_protected": True},
            ).status_code
            == 409
        )
        assert not host.pushes


def test_dirty_checkout_custom_commands_and_stale_revisions_never_get_priority(settings, agensh, repository):
    start = resolve(repository, "HEAD")
    git(repository, "checkout", "-qb", "factory/attempt")
    write(repository, "skills/infra/cli.py", "# changed\n")
    git(repository, "commit", "-qam", "candidate")
    end = resolve(repository, "HEAD")
    project = SimpleNamespace(affected_ci=True, checks=[["python3", "-V"], SKILLS])
    row = SimpleNamespace(id="attempt", generation="receiver", base_sha=start, head_sha=end, flow=None)
    checkout = dict(sha=end, branch="factory/attempt")
    args = (settings, project, None, row, repository, start, end, checkout)
    report = affected_ci.observe(*args)
    assert report["mode"] == "targeted" and report["prioritized"] == []
    assert report["order_reason"] == "custom"
    project.checks = [PLANNER, SKILLS, SKILLS]
    report = affected_ci.observe(*args)
    assert report["prioritized"] == [2, 3]
    row.affected_ci = report
    row.checkout = {"sha": start, "branch": "factory/attempt"}
    assert affected_ci.view(row) == report  # A published receipt is already pinned.
    row.head_sha = None
    assert affected_ci.view(row) == {"mode": "stale"}
    row.checkout = {"sha": end, "branch": "other"}
    assert affected_ci.view(row) == {"mode": "stale"}
    row.checkout = checkout
    assert affected_ci.view(row) == report
    row.head_sha = start
    assert affected_ci.view(row) == {"mode": "stale"}
    row.head_sha, row.generation = end, "replacement"
    assert affected_ci.view(row) == {"mode": "stale"}
    (repository / "dirty").touch()
    report = affected_ci.observe(*args)
    assert report["mode"] == "unavailable" and report["prioritized"] == []
    row.flow = {"kind": "checkpoint"}
    assert affected_ci.observe(*args) is None
