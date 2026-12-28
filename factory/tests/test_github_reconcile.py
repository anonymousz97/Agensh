"""Run-scoped GitHub evidence and the limits of repair after an interrupted write."""

import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from test_delivery import base
from test_github_delivery import candidate, refresh
from test_github_delivery import host as host
from test_integration import detail, request, reviewer
from test_verification import worker as worker

from agensh_factory import github_forge, github_sync, staging
from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Delivery, Project, Run, Task


@pytest.fixture
def published(client, project, repository, worker, host):
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    request(peer, project, row, row["head_sha"]).raise_for_status()
    worker.tick()
    assert len(host.pulls) == 1
    return row


def test_progress_git_and_role_scoped_refresh(client, project, host, published):
    from test_auth import member

    path = base(project)
    url = path + "/attempts/" + published["id"] + "/github/sync"
    viewer = member(client, "bob")
    client.put(path + "/members/bob", json={"role": "viewer"}).raise_for_status()
    assert viewer.post(url, json=dict(head_sha=published["head_sha"])).status_code == 403
    assert client.post(url, json=dict(head_sha="0" * 40)).status_code == 409
    assert (
        client.post(
            url.replace(project["id"], "a" * 32), json=dict(head_sha=published["head_sha"])
        ).status_code
        == 409
    )
    [item] = viewer.get(path + "/progress/page").json()["items"]
    refs = viewer.get(path + "/git").json()["branches"]
    branch = next(b for b in refs if b["name"] == published["branch"])
    for data in [item, branch["attempt"]]:
        assert data["external"]["state"] == "open"
        assert data["external"]["url"].endswith("/pull/1")
        assert data["external"]["synced_at"] and "fake-credential" not in str(data)


@pytest.mark.parametrize(
    "issue",
    [
        "head",
        "target",
        "repo",
        "author",
        "squash",
        "advanced",
        "review",
        "checks",
        "revoked",
        "bot",
        "no-actor",
    ],
)
def test_external_merge_alone_never_completes_the_task(client, project, worker, host, published, issue):
    pr = host.pulls[1]
    host.green()
    sha = host.merge(squash=issue == "squash")
    if issue == "head":
        pr["head"]["sha"] = published["base_sha"]
    if issue == "target":
        pr["base"]["ref"] = "another"
    if issue == "repo":
        pr["head"]["repo"]["id"] = 415
    if issue == "author":
        pr["user"]["id"] = 902
    if issue == "bot":
        pr["merged_by"]["type"] = "Bot"
    if issue == "no-actor":
        pr["merged_by"] = None
    if issue == "advanced":
        newer = git(host.root, "commit-tree", sha + "^{tree}", "-p", sha, "-m", "later")
        git(host.root, "update-ref", "refs/heads/main", newer)
    if issue == "review":
        host.votes[0]["commit_id"] = published["base_sha"]
    if issue == "checks":
        host.jobs[0]["conclusion"] = "failure"
    if issue == "revoked":
        client.delete(base(project) + "/members/alice").raise_for_status()
    pending = refresh(client, project, worker, published)
    assert pending["status"] == "review" and not pending["task_accepted"]
    with worker.sessions() as db:
        assert not db.get(Task, published["task_id"]).accepted_attempt_id
        assert (
            resolve(mirror_path(worker.settings, db.get(Project, project["id"])), "main")
            == published["base_sha"]
        )
        assert not db.get(Delivery, published["id"]).locked_project
    if issue == "revoked":
        assert pending["delivery"]["decision"] is None


def test_rejected_pull_closes_once_on_lost_ack(client, project, worker, host, published):
    url = base(project) + "/attempts/" + published["id"] + "/reject"
    client.post(
        url, json=dict(head_sha=published["head_sha"], reason="Please revise this draft")
    ).raise_for_status()
    host.lose = "PATCH"
    worker.tick()
    assert host.pulls[1]["state"] == "closed"
    row = refresh(client, project, worker, published)
    assert row["status"] == "rejected" and row["delivery"]["external"]["state"] == "closed"
    assert host.requests.count(("PATCH", "/pulls/1")) == 1
    assert resolve(host.root, "main") == published["base_sha"]


def test_closed_pr_with_a_synthetic_sha_does_not_count_as_merged(client, project, worker, host, published):
    host.green()
    host.pulls[1].update(state="closed", merge_commit_sha="a" * 40)
    closed = refresh(client, project, worker, published)
    evidence = closed["delivery"]["external"]
    assert evidence["phase"] == "closed" and evidence["merged_sha"] is None
    assert closed["status"] == "review" and not closed["task_accepted"]
    with worker.sessions() as db:
        assert db.get(Delivery, published["id"]).next_sync_at is None
    host.pulls[1].update(state="open")
    assert refresh(client, project, worker, published)["delivery"]["external"]["state"] == "open"
    merged = host.merge()
    result = refresh(client, project, worker, published)
    assert result["task_accepted"] and result["delivery"]["receipt"]["merge_sha"] == merged
    assert len(host.pushes) == len(host.pulls) == 1


def test_rejection_will_not_close_a_changed_pr(client, project, worker, host, published):
    url = base(project) + "/attempts/" + published["id"] + "/reject"
    client.post(
        url, json=dict(head_sha=published["head_sha"], reason="Please revise this draft")
    ).raise_for_status()
    host.pulls[1]["head"]["ref"] = "other"
    worker.tick()
    assert host.pulls[1]["state"] == "open"
    assert detail(client, project, published)["delivery"]["error"]


def test_owner_can_record_a_merge_that_raced_rejection(client, project, worker, host, published):
    path = base(project) + "/attempts/" + published["id"]
    body = dict(head_sha=published["head_sha"], reason="Return to the author")
    client.post(path + "/reject", json=body).raise_for_status()
    host.green()
    sha = host.merge()
    worker.tick()
    row = detail(client, project, published)
    assert row["delivery"]["external"]["state"] == "merged"
    assert row["status"] == "rejected" and not row["task_accepted"]
    with worker.sessions() as db:
        assert db.get(Delivery, published["id"]).next_sync_at is None
        version = db.get(Task, published["task_id"]).version
    resolution = dict(
        head_sha=published["head_sha"], merged_sha=sha, reason="Confirmed merge after rejection"
    )
    for _ in range(2):
        client.post(path + "/reject", json=resolution).raise_for_status()
    assert client.post(path + "/reject", json={**resolution, "reason": "Second choice"}).status_code == 409
    result = detail(client, project, published)
    assert result["review"]["retired_merge_sha"] == sha and result["review"]["reason"] == body["reason"]
    assert result["delivery"]["external"]["phase"] == "retired"
    assert not result["task_accepted"] and not result["delivery"]["receipt"]
    assert ("PATCH", "/pulls/1") not in host.requests
    with worker.sessions() as db:
        assert db.get(Task, published["task_id"]).version == version
    assert client.get(base(project) + "/git").json()["base_sha"] == published["base_sha"]


def test_one_lease_and_expired_work_is_reclaimable(worker, host, published):
    with worker.sessions.begin() as db:
        db.get(Delivery, published["id"]).next_sync_at = 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        tickets = list(pool.map(lambda _: github_sync.claim(worker.sessions), range(2)))
    [ticket] = [t for t in tickets if t]
    with worker.sessions.begin() as db:
        saved = db.get(Delivery, published["id"])
        saved.lease_until = 0
        saved.next_sync_at = 0
    new = github_sync.claim(worker.sessions)
    assert new.attempt_id == ticket.attempt_id and new.lease_id != ticket.lease_id
    with pytest.raises(github_sync.Superseded):
        github_sync.Sync(worker.sessions, worker.settings, ticket).process()
    assert len(host.pulls) == len(host.pushes) == 1


@pytest.mark.parametrize("method,code", [("POST", 422), ("PATCH", 403)])
def test_explicit_write_refusal_waits_for_owner_retry(
    client, project, repository, worker, host, monkeypatch, method, code
):
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    path = base(project) + "/attempts/" + row["id"]
    request(peer, project, row, row["head_sha"]).raise_for_status()
    if method == "PATCH":
        worker.tick()
        client.post(
            path + "/reject", json=dict(head_sha=row["head_sha"], reason="Review declined")
        ).raise_for_status()
    original = host.reply

    def refused(request):
        if request.method == method:
            return httpx.Response(code, text="private forge diagnostics")
        return original(request)

    with monkeypatch.context() as patch:
        patch.setattr(host, "reply", refused)
        worker.tick()
    problem = detail(client, project, row)["delivery"]
    assert str(code) in problem["error"] and "private forge diagnostics" not in str(problem)
    with worker.sessions() as db:
        assert db.get(Delivery, row["id"]).next_sync_at is None
    worker.tick()
    assert not host.pulls if method == "POST" else host.pulls[1]["state"] == "open"
    result = refresh(peer, project, worker, row)
    assert not result["delivery"]["error"]
    assert len(host.pushes) == len(host.pulls) == 1
    assert host.pulls[1]["state"] == ("open" if method == "POST" else "closed")


@pytest.mark.parametrize("where", ["create", "checks", "close"])
def test_quota_deferred_even_after_restart_or_manual_refresh(
    client, project, repository, worker, host, monkeypatch, where
):
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    path = base(project) + "/attempts/" + row["id"]
    body = dict(head_sha=row["head_sha"])
    request(peer, project, row, row["head_sha"]).raise_for_status()
    if where == "close":
        worker.tick()
        client.post(path + "/reject", json={**body, "reason": "Please close this PR"}).raise_for_status()
    normal = host.reply
    seen = []
    target = {"create": ("POST", "pulls"), "checks": ("GET", "check-runs"), "close": ("PATCH", "1")}[where]

    def reply(request):
        key = request.method, request.url.path.split("/")[-1]
        seen.append(key)
        if key == target:
            return httpx.Response(429, headers={"Retry-After": "180"}, text="secret-value")
        return normal(request)

    before = time.time()
    with monkeypatch.context() as patch:
        patch.setattr(github_forge, "quota", github_forge.Quota())
        patch.setattr(host, "reply", reply)
        worker.tick()
        with pytest.raises(github_forge.RateLimited):
            with github_forge.client("fake-credential") as api:
                github_forge.GitHub(api, "fake-credential", "demo/widgets").get("/user")
    assert seen[-1] == target
    deferred = detail(client, project, row)["delivery"]
    retry = deferred["external"]["retry_at"]
    assert type(retry) is int
    assert retry >= before + 180 and deferred["external"]["sync_failed"]
    assert "secret-value" not in str(deferred)
    worker.recover()
    assert client.post(path + "/github/sync", json=body).json() == {"state": "deferred", "retry_at": retry}
    count = len(host.requests)
    worker.tick()
    assert len(host.requests) == count
    with worker.sessions.begin() as db:
        ticket = db.get(Delivery, row["id"])
        assert ticket.next_sync_at == retry
        ticket.external = {**ticket.external, "retry_at": 0}
        ticket.next_sync_at = 0
    worker.tick()
    result = detail(client, project, row)["delivery"]
    assert not result["external"].get("retry_at") and not result["error"]
    assert len(host.pulls) == len(host.pushes) == 1
    assert host.pulls[1]["state"] == ("closed" if where == "close" else "open")


@pytest.mark.parametrize("invalid", ["deadline", "policy"])
def test_integration_rechecks_run_before_applying(client, project, worker, host, published, invalid):
    host.green()
    host.merge()
    with worker.sessions.begin() as db:
        ticket = db.get(Delivery, published["id"])
        run = db.get(Run, ticket.run_id)
        if invalid == "deadline":
            run.started_at = time.time() - run.duration - 1
        else:
            run.github_config = {**run.github_config, "required_checks": []}
        ticket.next_sync_at = 0
    github_sync.advance(worker.sessions, worker.settings)
    row = detail(client, project, published)
    assert row["status"] == "review" and row["delivery"]["error"]
    assert client.get(base(project) + "/git").json()["base_sha"] == published["base_sha"]


def test_recover_after_mirror_update_without_republishing(
    client, project, worker, host, published, monkeypatch
):
    host.green()
    sha = host.merge()

    def crash(*args):
        raise SystemExit("Lost DB transaction after successful update-ref")

    with monkeypatch.context() as patch:
        patch.setattr(staging, "accept", crash)
        with pytest.raises(SystemExit):
            refresh(client, project, worker, published)
    with worker.sessions.begin() as db:
        item = db.get(Delivery, published["id"])
        assert item.receipt["phase"] == "applying" and item.locked_project == project["id"]
        assert resolve(mirror_path(worker.settings, db.get(Project, project["id"])), "main") == sha
        assert db.get(Task, published["task_id"]).status == "review"
        item.lease_until = 0
        item.next_sync_at = 0
    # An already applied, fully journaled commit must survive a later outage.
    before = len(host.requests)
    host.login["id"] = 987
    worker.recover()
    worker.tick()
    row = detail(client, project, published)
    assert row["status"] == "accepted", row["delivery"]
    assert len(host.requests) == before
    assert len(host.pulls) == len(host.pushes) == 1


def test_pre_update_failure_releases_project_lock(client, project, worker, host, published, monkeypatch):
    host.green()
    host.merge()

    def fail(*args):
        raise OSError("failed before updating mirror")

    with monkeypatch.context() as patch:
        patch.setattr(github_sync, "git", fail)
        row = refresh(client, project, worker, published)
    assert row["status"] == "review" and row["delivery"]["external"]["sync_failed"]
    with worker.sessions() as db:
        ticket = db.get(Delivery, published["id"])
        assert not ticket.locked_project and ticket.receipt is None
    assert refresh(client, project, worker, published)["status"] == "accepted"


def test_drift_while_open_marks_last_observation_stale(client, project, worker, host, published):
    host.green()
    assert refresh(client, project, worker, published)["delivery"]["external"]["checks"]["state"] == "success"
    host.pulls[1]["base"]["sha"] = "a" * 40
    observed = refresh(client, project, worker, published)
    assert observed["delivery"]["error"] and observed["delivery"]["external"]["sync_failed"]
    [item] = client.get(base(project) + "/progress/page").json()["items"]
    assert item["external"]["sync_failed"]


def test_restore_never_resumes_pending_close(client, project, worker, host, published):
    from agensh_factory.restore_state import hold

    url = base(project) + "/attempts/" + published["id"] + "/reject"
    client.post(
        url, json=dict(head_sha=published["head_sha"], reason="Please revise this draft")
    ).raise_for_status()
    with worker.sessions.begin() as db:
        hold(
            db,
            worker.settings,
            dict(id="archive", projects={project["id"]: dict(base="main", head=published["base_sha"])}),
        )
        db.flush()
        assert db.get(Delivery, published["id"]).next_sync_at is None
        assert db.get(Delivery, published["id"]).external["phase"] == "archived"
        assert db.get(Project, project["id"]).github_config is None


def test_owner_can_retire_known_squash_without_replaying_or_accepting(
    client, project, worker, host, published, repository
):
    from test_auth import member
    from test_delivery import change, sync
    from test_runs import create_run

    host.green()
    sha = host.merge(squash=True)
    row = refresh(client, project, worker, published)
    assert row["status"] == "review" and row["delivery"]["external"]["merged_sha"] == sha
    path = base(project) + "/attempts/" + row["id"]
    reason = "Inspected unsupported squash on GitHub"
    decision = dict(head_sha=row["head_sha"], reason=reason)
    discard = {**decision, "merged_sha": sha}
    user = member(client, "bob")
    client.put(base(project) + "/members/bob", json={"role": "operator"}).raise_for_status()
    assert user.post(path + "/reject", json=discard).status_code == 403
    for invalid in (decision, {**discard, "merged_sha": row["head_sha"]}, {**discard, "revision": True}):
        assert client.post(path + "/reject", json=invalid).status_code == 409
    for _ in range(2):
        assert client.post(path + "/reject", json=discard).status_code == 200
    current = detail(client, project, published)
    assert not current["task_accepted"] and current["status"] == "rejected"
    assert current["delivery"]["external"]["phase"] == "retired"
    assert current["review"]["retired_merge_sha"] == sha
    assert client.post(path + "/github/sync", json={"head_sha": row["head_sha"]}).status_code == 409
    requests = len(host.requests)
    worker.tick()
    assert len(host.requests) == requests
    assert resolve(host.root, "main") == sha
    assert client.get(base(project) + "/git").json()["base_sha"] == row["base_sha"]
    change(repository, "A fresh local reconciliation")
    assert (
        sync(client, project, create_run(client, project), key="fresh-sync-after-squash")["status"]
        == "queued"
    )


@pytest.mark.parametrize("change", ["ci", "review"])
def test_invalidate_github_evidence_during_fetch(
    client, project, worker, host, published, monkeypatch, change
):
    from agensh_factory import github_forge

    host.green()
    host.merge()

    def deliver(*args, **kwargs):
        value = host.transport(*args, **kwargs)
        assert args[3] == "fetch"
        if change == "ci":
            host.jobs[0]["conclusion"] = "failure"
        else:
            host.votes[0]["state"] = "DISMISSED"
        return value

    monkeypatch.setattr(github_forge, "remote_git", deliver)
    row = refresh(client, project, worker, published)
    assert row["status"] == "review"
    evidence = row["delivery"]["external"]
    assert (
        evidence["checks"]["gate"] == "failure"
        if change == "ci"
        else evidence["reviews"]["state"] == "pending"
    )
    assert client.get(base(project) + "/git").json()["base_sha"] == published["base_sha"]
    assert client.get(base(project) + "/progress").json()["accepted"] == 0


def test_restart_before_compare_and_swap_releases_unused_intent(
    client, project, worker, host, published, monkeypatch
):
    host.green()
    host.merge()

    def crash(*args):
        raise SystemExit("Terminated before update-ref")

    with monkeypatch.context() as patch:
        patch.setattr(github_sync, "git", crash)
        with pytest.raises(SystemExit):
            refresh(client, project, worker, published)
    with worker.sessions.begin() as db:
        item = db.get(Delivery, published["id"])
        assert item.receipt["phase"] == "applying" and item.locked_project == project["id"]
        assert (
            resolve(mirror_path(worker.settings, db.get(Project, project["id"])), "main")
            == published["base_sha"]
        )
        item.lease_until = item.next_sync_at = 0
    host.votes[0]["state"] = "DISMISSED"
    worker.recover()
    worker.tick()
    with worker.sessions() as db:
        item = db.get(Delivery, published["id"])
        assert item.receipt is None and item.locked_project is None
        assert item.external["reviews"]["state"] == "pending"
        assert db.get(Task, published["task_id"]).status == "review"
