"""A reviewer authorizes one revision. Only the runner may apply it."""

import os

import pytest
from test_auth import member
from test_delivery import base, change, execute, service, sync

from agensh_factory.gitops import mirror_path, resolve
from agensh_factory.models import Delivery, Project, Run

pytestmark = pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="requires Docker")


def reviewer(client, project):
    other = member(client)
    path = base(project) + "/members/alice"
    assert client.put(path, json={"role": "owner"}).status_code == 200
    return other


def request(peer, project, attempt, sha, protected=False):
    return peer.post(
        base(project) + "/attempts/" + attempt["id"] + "/accept",
        json={
            "head_sha": sha,
            "reason": "Compared patch and checked both revisions",
            "confirm_protected": protected,
        },
    )


def detail(client, project, attempt):
    return client.get(base(project) + "/attempts/" + attempt["id"]).json()


def test_only_independent_current_owner_can_merge_protected_files(client, project, repository, settings):
    peer = reviewer(client, project)
    original = resolve(repository, "HEAD")
    with service(client, project, settings) as (runner, run):
        (repository / "AGENTS.md").write_text("Read the local test guide.\n")
        sha = change(repository, "safe")
        item = sync(client, project, run)
        execute(runner)
        observed = detail(peer, project, item)
        assert observed["status"] == "review", observed["error"]
        assert observed["delivery"]["protected_paths"] == ["AGENTS.md"]
        assert not detail(client, project, item)["delivery"]["can_approve"]
        assert request(client, project, item, sha, True).status_code == 409
        assert request(peer, project, item, sha, False).status_code == 409
        assert request(peer, project, item, original, True).status_code == 409
        accepted = request(peer, project, item, sha, True)
        assert accepted.status_code == 202, accepted.text
        assert request(peer, project, item, sha, True).status_code == 202
        assert detail(client, project, item)["status"] == "accepting"
        assert client.delete(base(project) + "/members/alice").status_code == 200
        runner.tick()
        denied = detail(client, project, item)
        assert denied["status"] == "review" and "authority" in denied["delivery"]["error"]
        with runner.sessions() as db:
            mirror = mirror_path(settings, db.get(Project, project["id"]))
        assert resolve(mirror, "main") == original
        client.put(base(project) + "/members/alice", json={"role": "owner"})
        assert request(peer, project, item, sha, True).status_code == 202
        runner.tick()
        result = detail(peer, project, item)
        assert result["status"] == "accepted", result["delivery"]
        assert result["delivery"]["receipt"]["merge_sha"] == sha == resolve(mirror, "main")
        assert result["review"]["actor"] == "alice"
        assert client.get(base(project) + "/progress").json()["accepted"] == 1
        from agensh_factory import stack

        with runner.sessions() as db:
            delivery = db.get(Delivery, item["id"])
            current = db.get(Run, run["id"])
        with stack.connect(settings, current) as repo:
            assert repo.head("main") == sha
            assert repo.get(f"/pulls/{delivery.pull}")["merged"]
            assert repo.get(f"/issues/{delivery.issue}")["state"] == "closed"


def expire(runner, item):
    with runner.sessions.begin() as db:
        db.get(Delivery, item["id"]).lease_until = 0


def test_crash_after_merge_reconciles_without_replaying(client, project, repository, settings, monkeypatch):
    from agensh_factory import forge_policy
    from agensh_factory.integration import claim
    from agensh_factory.runner import Runner

    peer = reviewer(client, project)
    original = resolve(repository, "HEAD")
    with service(client, project, settings) as (runner, run):
        sha = change(repository, "merge once")
        item = sync(client, project, run)
        execute(runner)
        assert request(peer, project, item, sha).status_code == 202
        real = forge_policy.merge
        calls = []

        def interrupt(*args, **kwargs):
            calls.append(1)
            real(*args, **kwargs)
            raise SystemExit("injected after remote merge before receipt")

        monkeypatch.setattr(forge_policy, "merge", interrupt)
        with pytest.raises(SystemExit):
            runner.tick()
        assert claim(runner.sessions) is None
        with runner.sessions() as db:
            mirror = mirror_path(settings, db.get(Project, project["id"]))
            receipt = db.get(Delivery, item["id"]).receipt
            assert receipt["phase"] == "requested" and receipt["head_sha"] == sha
        assert resolve(mirror, "main") == original
        expire(runner, item)
        restored = Runner(settings)
        try:
            restored.recover()
            restored.tick()
            assert detail(peer, project, item)["status"] == "accepted"
            assert resolve(mirror, "main") == sha and calls == [1]
        finally:
            restored.pool.shutdown()
            restored.engine.dispose()


def test_sync_drift_before_worker_stops_merge(client, project, repository, settings):
    peer = reviewer(client, project)
    initial = resolve(repository, "HEAD")
    with service(client, project, settings) as (runner, run):
        sha = change(repository, "one")
        item = sync(client, project, run)
        execute(runner)
        assert request(peer, project, item, sha).status_code == 202
        change(repository, "another")
        runner.tick()
        current = detail(client, project, item)
        assert current["status"] == "review" and "Source changed" in current["delivery"]["error"]
        with runner.sessions() as db:
            assert resolve(mirror_path(settings, db.get(Project, project["id"])), "main") == initial


def test_lost_ack_before_merge_requires_verified_withdrawal(
    client, project, repository, settings, monkeypatch
):
    from agensh_factory import stack
    from agensh_factory.forge import Forge

    peer = reviewer(client, project)
    initial = resolve(repository, "HEAD")
    with service(client, project, settings) as (runner, run):
        sha = change(repository, "abort safely")
        item = sync(client, project, run)
        execute(runner)
        assert request(peer, project, item, sha).status_code == 202
        real = Forge.request
        sent = []

        def lose_connection(self, method, path, **kw):
            if method == "POST" and path.endswith("/merge"):
                sent.append(path)
                raise TimeoutError("simulated lost acknowledgement")
            return real(self, method, path, **kw)

        monkeypatch.setattr(Forge, "request", lose_connection)
        runner.tick()
        assert detail(peer, project, item)["delivery"]["state"] == "unknown"
        expire(runner, item)
        runner.tick()
        assert detail(peer, project, item)["status"] == "accepting" and len(sent) == 1
        url = base(project) + "/attempts/" + item["id"] + "/withdraw"
        reason = "Verified remote state and requested close if still unmerged"
        assert peer.post(url, json=dict(head_sha=initial, reason=reason)).status_code == 409
        assert peer.post(url, json=dict(head_sha=sha, reason=reason)).status_code == 202
        runner.tick()
        result = detail(peer, project, item)
        assert result["status"] == "rejected" and result["delivery"]["receipt"]["phase"] == "withdrawn"
        with runner.sessions() as db:
            current = db.get(Run, run["id"])
            assert db.get(Delivery, item["id"]).locked_project is None
        with stack.connect(settings, current) as repo:
            pr = repo.get("/pulls/" + str(result["delivery"]["pull"]))
            assert not pr["merged"] and pr["state"] == "closed"
            assert repo.head("main") == initial
        assert len(sent) == 1
