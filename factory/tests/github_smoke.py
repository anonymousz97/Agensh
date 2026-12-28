"""Explicit-only GitHub.com smoke. This file is outside normal pytest discovery."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from test_delivery import base, execute, sync
from test_integration import detail, request, reviewer
from test_runs import action, create_run, latest
from test_verification import worker as worker

from agensh_factory import github_forge
from agensh_factory.github_api import GitHubConfig
from agensh_factory.gitops import git, resolve
from agensh_factory.models import identifier


def exercise(client, runner, checkout, target):
    config = GitHubConfig(repo=target).model_dump()
    with github_forge.connect(SimpleNamespace(github_config=config), preflight=True) as repo:
        metadata = repo.get("")
        if metadata.get("private") is not True or metadata.get("default_branch") != "main":
            raise ValueError("Use a disposable private GitHub repository with main as the default branch")
        expected = repo.identity
        baseline = repo.head("main")
        assert baseline
        checkout.mkdir()
        git(checkout, "init", "-q", "-b", "main")
        repo.fetch(checkout, baseline)
        git(checkout, "checkout", "-q", "-b", "main", baseline)
        git(checkout, "remote", "add", "origin", repo.url)
    git(checkout, "config", "user.name", "Factory smoke")
    git(checkout, "config", "user.email", "smoke@localhost")
    marker = "factory-smoke-" + identifier() + ".txt"
    check = [
        "python3",
        "-c",
        f"from pathlib import Path; p=Path('{marker}'); assert not p.exists() or p.read_text()=='Factory smoke'",
    ]
    project = (
        client.post(
            "/api/projects",
            json=dict(
                name="Disposable GitHub smoke",
                repository=str(checkout),
                require_pr=True,
                checks=[check],
            ),
        )
        .raise_for_status()
        .json()
    )
    root = base(project)
    peer = reviewer(client, project)
    client.put(root + "/github", json={"config": config}).raise_for_status()
    run = create_run(client, project, delivery="github", runtime="checks", timeout=60)
    action(client, project, run, "start").raise_for_status()
    runner.tick()
    started = latest(client, project, run)
    assert started["state"] == "running", started.get("reason")
    assert started["github_config"]["identity"] == expected
    with (checkout / marker).open("x") as f:
        f.write("Factory smoke")
    git(checkout, "add", "--", marker)
    git(checkout, "commit", "-qm", "Verify Factory draft PR delivery")
    head = resolve(checkout, "HEAD")
    queued = sync(client, project, run)
    execute(runner)
    row = detail(client, project, queued)
    assert row["status"] == "review" and row["head_sha"] == head and row["base_sha"] == baseline
    print("Disposable branch", row["branch"], flush=True)
    try:
        request(peer, project, row, head).raise_for_status()
        runner.tick()
        delivery = detail(client, project, row)["delivery"]
        info = delivery["external"]
        assert info["state"] == "open" and info["draft"], delivery["error"]
        print("Disposable PR", info["url"], flush=True)
    finally:
        # Even an uncertain POST must be reconciled by the worker before closing anything.
        client.post(
            root + "/attempts/" + row["id"] + "/reject",
            json=dict(head_sha=head, reason="Finished disposable GitHub delivery smoke"),
        ).raise_for_status()
        runner.tick()
        closed = detail(client, project, row)["delivery"]
        assert closed["external"]["state"] == "closed", closed["error"]
    with github_forge.connect(SimpleNamespace(github_config=started["github_config"])) as repo:
        assert repo.head("main") == baseline
    assert resolve(checkout, "HEAD") == head


@pytest.fixture
def tmp_path(tmp_path_factory):
    with TemporaryDirectory(dir=tmp_path_factory.getbasetemp(), prefix="github-smoke-") as directory:
        yield Path(directory).resolve()


@pytest.mark.skipif(os.getenv("FACTORY_LIVE_GITHUB") != "1", reason="Explicit GitHub smoke only")
@pytest.mark.parametrize("settings", ["sqlite"], indirect=True)
def test_live_github_draft(client, worker, tmp_path):
    exercise(client, worker, tmp_path / "checkout", os.environ["FACTORY_GITHUB_SMOKE_REPO"])
