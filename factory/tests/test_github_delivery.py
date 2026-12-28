"""API, real Git and a worker. Never contact GitHub or use a real gh account."""

import os

import pytest
from forge import forge as forge
from github_fixture import Sandbox
from test_delivery import base, change, execute, sync
from test_github_config import CONFIG
from test_integration import detail, request, reviewer
from test_runs import action, create_run, latest
from test_verification import worker as worker

from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Attempt, Delivery, Project, Run, Task


@pytest.fixture
def host(repository):
    with Sandbox(repository).install() as remote:
        yield remote


def start(client, project, worker, *, runtime="checks", workflow="manual", config=CONFIG):
    client.put(base(project) + "/github", json={"config": config}).raise_for_status()
    run = create_run(client, project, delivery="github", runtime=runtime, workflow=workflow, timeout=30)
    action(client, project, run, "start").raise_for_status()
    worker.tick()
    run = latest(client, project, run)
    assert run["state"] == "running", run["reason"]
    assert run["github_config"]["identity"] == run["preflight"]["github"]
    assert run["preflight"]["github"]["login"] == "test-publisher"
    return run


def candidate(client, project, repository, worker, *, protected=False, config=CONFIG):
    run = start(client, project, worker, config=config)
    if protected:
        (repository / "AGENTS.md").write_text("instructions")
    change(repository, "Ready to review")
    row = sync(client, project, run)
    execute(worker)
    return detail(client, project, row)


def refresh(client, project, worker, row):
    url = base(project) + "/attempts/" + row["id"] + "/github/sync"
    for _ in range(2):
        response = client.post(url, json={"head_sha": row["head_sha"]})
        assert response.status_code == 202, response.text
    worker.tick()
    return detail(client, project, row)


def test_bound_preflight_and_revocation(client, project, repository, worker, host):
    run = start(client, project, worker)
    action(client, project, run, "pause").raise_for_status()
    worker.tick()
    host.login["id"] = 987
    action(client, project, latest(client, project, run), "resume").raise_for_status()
    worker.tick()
    observed = latest(client, project, run)
    assert observed["state"] == "failed" and "account" in observed["reason"]
    assert observed["github_config"]["identity"]["user_id"] == 42
    assert not host.pushes


def test_link_uses_the_canonical_repository_name(client, project, repository, worker, host):
    host.repository["full_name"] = "Demo/Widgets"
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    request(peer, project, row, row["head_sha"]).raise_for_status()
    worker.tick()
    external = detail(client, project, row)["delivery"]["external"]
    assert external["url"] == f"https://github.com/{external['repo']}/pull/1"


def test_owner_can_inspect_every_outgoing_commit_on_held_branch(client, project, repository, worker, host):
    from test_auth import member

    peer = reviewer(client, project)
    viewer = member(client, "bob")
    client.put(base(project) + "/members/bob", json={"role": "viewer"}).raise_for_status()
    run = start(client, project, worker)
    transient = repository / "AGENTS.md"
    transient.write_text("first version")
    first = change(repository, "first")
    transient.unlink()
    last = change(repository, "second")
    row = sync(client, project, run)
    execute(worker)
    info = detail(peer, project, row)
    assert info["delivery"]["external"]["commits"] == 2
    assert info["delivery"]["protected_paths"] == ["AGENTS.md"]
    url = base(project) + "/attempts/" + row["id"] + "/github/commits"
    assert viewer.get(url, params={"head_sha": last}).status_code == 403
    assert peer.get(url, params={"head_sha": first}).status_code == 409
    history = peer.get(url, params={"head_sha": last}).raise_for_status().json()
    assert [item["sha"] for item in history] == [last, first]
    assert history[1]["parents"] == [info["base_sha"]]
    assert not host.pushes


def test_changed_remote_after_preflight_blocks_publication(client, project, worker, host, repository):
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    request(peer, project, row, row["head_sha"]).raise_for_status()
    git(repository, "remote", "set-url", "--push", "origin", "git@github.com:other/repo.git")
    worker.tick()
    assert not host.pushes
    assert detail(client, project, row)["delivery"]["error"]


def test_disposable_smoke_does_not_touch_default_branch(client, worker, host, tmp_path):
    from github_smoke import exercise

    original = resolve(host.root, "main")
    host.repository.update(private=False, default_branch="main")
    with pytest.raises(ValueError, match="private"):
        exercise(client, worker, tmp_path / "invalid", CONFIG["repo"])
    assert not host.pushes
    host.repository.update(private=True)
    exercise(client, worker, tmp_path / "clone", CONFIG["repo"])
    assert resolve(host.root, "main") == original
    assert len(host.pushes) == 1 and host.pulls[1]["state"] == "closed"
    assert host.pulls[1]["draft"] and not host.pulls[1]["merged"]


def test_github_owner_authorizes_one_protected_publish_and_actual_merge(
    client, project, repository, worker, host
):
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker, protected=True)
    head = row["head_sha"]
    assert row["status"] == "review", row["error"]
    assert row["delivery"]["protected_paths"] == ["AGENTS.md"]
    assert not host.pushes
    assert request(client, project, row, head, True).status_code == 409
    assert request(peer, project, row, head, False).status_code == 409
    for _ in range(2):
        assert request(peer, project, row, head, True).status_code == 202
    worker.tick()
    observed = detail(client, project, row)
    assert observed["status"] == "review"
    d = observed["delivery"]
    assert d["external"]["state"] == "open", d
    assert d["pull"] == 1 and d["external"]["url"] == "https://github.com/demo/widgets/pull/1"
    assert d["external"]["checks"]["state"] == "unknown"
    assert host.pulls[1]["draft"] and row["id"] in host.pulls[1]["body"]
    assert "private fixture" not in host.pulls[1]["body"] and "python3" not in host.pulls[1]["body"]
    assert host.pushes == [f"{head}:refs/heads/factory/{row['id']}"]
    assert resolve(host.root, "main") == row["base_sha"]
    with worker.sessions() as db:
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
    merged = host.merge()
    assert merged != head and resolve(mirror, "main") == row["base_sha"]
    pending = refresh(client, project, worker, row)
    assert pending["status"] == "review" and pending["delivery"]["external"]["state"] == "merged"
    assert client.get(base(project) + "/progress").json()["accepted"] == 0
    host.green()
    accepted = refresh(peer, project, worker, row)
    assert accepted["status"] == "accepted", accepted["delivery"]
    assert accepted["review"]["actor"] == "alice"
    assert accepted["delivery"]["receipt"]["merge_sha"] == merged == resolve(mirror, "main")
    assert accepted["head_sha"] == head == resolve(repository, "HEAD")
    assert not git(repository, "status", "--porcelain")
    assert client.get(base(project) + "/progress").json()["accepted"] == 1
    assert host.requests.count(("POST", "/pulls")) == 1
    with worker.sessions() as db:
        assert db.get(Task, row["task_id"]).accepted_attempt_id == row["id"]
        assert db.get(Delivery, row["id"]).locked_project is None


@pytest.mark.parametrize(
    "drift", ["mirror", "remote", "source", "authority", "destination", "generation", "checks", "branch"]
)
def test_drift_cannot_publish(client, project, repository, worker, host, drift):
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    head = row["head_sha"]
    assert request(peer, project, row, head).status_code == 202
    with worker.sessions.begin() as db:
        if drift == "mirror":
            git(
                mirror_path(worker.settings, db.get(Project, project["id"])),
                "update-ref",
                "refs/heads/main",
                head,
            )
        if drift == "checks":
            db.get(Delivery, row["id"]).base_checks = []
        if drift == "generation":
            db.get(Attempt, row["id"]).generation = "changed"
    if drift == "remote":
        git(host.root, "commit-tree", "HEAD^{tree}", "-m", "different")
        sha = git(host.root, "commit-tree", "HEAD^{tree}", "-m", "other base")
        git(host.root, "update-ref", "refs/heads/main", sha)
    if drift == "branch":
        git(host.root, "update-ref", "refs/heads/" + row["branch"], row["base_sha"])
    if drift == "source":
        change(repository, "changed source")
    if drift == "authority":
        client.delete(base(project) + "/members/alice").raise_for_status()
    if drift == "destination":
        client.put(base(project) + "/github", json={"previous": CONFIG, "config": None}).raise_for_status()
    worker.tick()
    assert not host.pulls and not host.pushes
    assert detail(client, project, row)["status"] == "review"


@pytest.mark.parametrize("lost", ["POST", "push"])
def test_lost_publish_ack_reconciles_without_replay(client, project, worker, host, repository, lost):
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    request(peer, project, row, row["head_sha"]).raise_for_status()
    host.lose = lost
    worker.tick()
    assert "fake-credential" not in str(detail(client, project, row))
    worker.recover()
    result = refresh(peer, project, worker, row)
    assert result["delivery"]["pull"] == 1
    assert len(host.pushes) == host.requests.count(("POST", "/pulls")) == 1
    assert result["status"] == "review"


def test_no_push_for_failed_head(client, project, repository, worker, host):
    host.fail_checks = True
    row = candidate(client, project, repository, worker)
    assert row["status"] == "failed" and row["delivery"]["state"] == "blocked"
    assert not host.pushes and not host.pulls


@pytest.mark.parametrize(
    "case", ["absent", "failed", "unavailable", "required-unavailable", "required-plus-optional", "bad-local"]
)
def test_local_ci_is_mandatory_github_checks_are_selective(client, project, repository, worker, host, case):
    peer = reviewer(client, project)
    required = ["unit"] if case.startswith("required-") else []
    row = candidate(client, project, repository, worker, config={**CONFIG, "required_checks": required})
    request(peer, project, row, row["head_sha"]).raise_for_status()
    worker.tick()
    host.green()
    host.merge()
    if case == "absent":
        host.jobs = []
    if case == "failed":
        host.jobs[0]["conclusion"] = "failure"
    if case.endswith("unavailable"):
        host.checks_unavailable = True
    if case == "required-plus-optional":
        host.statuses = [dict(id=12, context="preview", state="failure")]
    if case == "bad-local":
        with worker.sessions.begin() as db:
            db.get(Delivery, row["id"]).base_checks = []
    result = refresh(client, project, worker, row)
    assert result["task_accepted"] == (case not in ("required-unavailable", "bad-local")), result["delivery"]
    info = result["delivery"]["external"]["checks"]
    assert info["required"] == required
    if case.endswith("unavailable"):
        assert info["state"] == "unavailable" and info["total"] is None
    if not required:
        assert info["gate"] == "local"


@pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="requires Docker CI image")
def test_github_docker_ci_without_gitea(client, project, repository, worker):
    peer = reviewer(client, project)
    with Sandbox(repository).install(docker=True) as remote:
        row = candidate(client, project, repository, worker, config={"repo": CONFIG["repo"]})
        assert row["status"] == "review", row["error"]
        assert row["checks"][0]["source"] == "docker"
        with worker.sessions() as db:
            run = db.get(Run, row["run_id"])
            assert "gitea" not in run.preflight
            image = run.preflight["docker"]["ci_image_id"]
            assert (
                db.get(Delivery, row["id"]).base_checks[0]["image_id"]
                == row["checks"][0]["image_id"]
                == image
            )
        assert not remote.pushes
        request(peer, project, row, row["head_sha"]).raise_for_status()
        worker.tick()
        remote.green()
        remote.jobs[0]["conclusion"] = "failure"
        merge = remote.merge()
        result = refresh(client, project, worker, row)
        assert result["task_accepted"] and result["delivery"]["receipt"]["merge_sha"] == merge
        checks = result["delivery"]["external"]["checks"]
        assert checks["gate"] == "local" and checks["optional_failures"] == 1


def test_dropping_a_required_check_does_not_weaken_an_open_pr(client, project, repository, worker, host):
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    request(peer, project, row, row["head_sha"]).raise_for_status()
    worker.tick()
    host.green()
    host.jobs = []
    host.merge()
    client.put(
        base(project) + "/github", json={"previous": CONFIG, "config": {"repo": CONFIG["repo"]}}
    ).raise_for_status()
    observed = refresh(client, project, worker, row)
    assert observed["delivery"]["external"]["checks"]["missing"] == ["unit"]
    assert not observed["task_accepted"]
    host.green()
    assert refresh(client, project, worker, row)["task_accepted"]


def test_git_http_transport_with_an_authenticated_loopback_remote(forge, repository, tmp_path):
    """Use the actual credential helper and Git protocol, without any GitHub.com traffic."""
    from agensh_factory.github_forge import GitHub
    from agensh_factory.gitops import GitError

    owner = forge.provision("x-access-token")
    repo = GitHub(None, owner["password"], "x-access-token/widgets")
    repo.url = forge.source(tmp_path, owner, "widgets")
    branch = "factory/" + "1" * 32
    local = resolve(repository, "main")
    with forge.client(owner) as client:

        def tip(name):
            return client.get(f"/repos/{repo.name}/branches/{name}").raise_for_status().json()["commit"]["id"]

        upstream = tip("main")
        repo.fetch(repository, upstream)
        assert resolve(repository, upstream) == upstream
        assert resolve(repository, "main") == local
        repo.push(repository, local, branch)
        assert tip(branch) == local
        git(repository, "commit", "--allow-empty", "-qm", "new")
        with pytest.raises(GitError):
            repo.push(repository, resolve(repository, "HEAD"), branch)
        assert tip(branch) == local and tip("main") == upstream
    assert owner["password"] not in (repository / ".git/config").read_text()
