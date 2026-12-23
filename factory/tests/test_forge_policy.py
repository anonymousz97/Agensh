"""Run against Gitea itself. A commit-changing push must invalidate the previous decision."""

import time
from uuid import uuid4

import pytest
from forge import forge  # noqa: F401

from agensh_factory.domain import Rejected
from agensh_factory.forge import Forge
from agensh_factory.gitops import git, resolve


def commit(repo, message):
    (repo / "README.md").write_text(message + "\n")
    git(repo, "commit", "-qam", message)
    return resolve(repo, "HEAD")


def test_stale_review_and_pinned_merge_on_gitea(forge, repository, settings):  # noqa: F811
    from agensh_factory import forge_policy as policy
    from agensh_factory import stack

    owner = forge.provision("bot-" + uuid4().hex[:10])
    reviewer = forge.provision("peer-" + uuid4().hex[:10])
    branch = "factory/" + uuid4().hex
    with forge.client(owner) as client, forge.client(reviewer) as other:
        repo = Forge(forge.url, owner, client, after_push=lambda: stack.flush_queues(forge.container))
        peer = Forge(forge.url, owner, other)
        base = resolve(repository, "HEAD")
        repo.seed(repository, "main", base)
        policy.protect(repo, "main")
        policy.protect(repo, "main")
        policy.invite(repo, reviewer["username"])
        git(repository, "checkout", "-qb", branch)
        first = commit(repository, "first")
        repo.push(repository, first, branch)
        number = policy.open_pull(repo, "main", branch, "change", "task")
        assert policy.open_pull(repo, "main", branch, "change", "task") == number
        policy.ready(repo, number, first, base)
        policy.approve(peer, number, first, "evidence 1")
        approved = policy.approval(settings, repo, number, first, reviewer["username"])
        assert approved
        second = commit(repository, "second")
        repo.push(repository, second, branch)
        policy.ready(repo, number, second, base)
        old = repo.get(f"/pulls/{number}/reviews")[0]
        print("after push", {k: old[k] for k in ("commit_id", "state", "stale", "dismissed")})
        assert old["commit_id"] == first
        assert not policy.approval(settings, repo, number, second, reviewer["username"])
        with pytest.raises(Rejected):
            repo.request(
                "POST", f"/pulls/{number}/merge", data={"Do": "fast-forward-only", "head_commit_id": first}
            )
        assert repo.head("main") == base
        for context in policy.CONTEXTS:
            policy.status(repo, second, context, "success")
        with pytest.raises(Rejected, match="approval"):
            policy.merge(settings, repo, number, second, base, branch, "main", reviewer["username"], approved)
        policy.approve(peer, number, second, "evidence 2")
        latest = policy.approval(settings, repo, number, second, reviewer["username"])
        assert latest and latest != approved
        assert policy.statuses(repo, second)
        policy.status(repo, second, policy.HEAD, "pending")
        assert not policy.statuses(repo, second)
        policy.status(repo, second, policy.HEAD, "success")
        policy.merge(settings, repo, number, second, base, branch, "main", reviewer["username"], latest)
        deadline = time.monotonic() + 10
        while repo.head("main") != second and time.monotonic() < deadline:
            time.sleep(0.1)
        assert repo.head("main") == second
        merged = repo.get("/pulls/" + str(number))
        assert merged["merged"] and merged["merge_commit_sha"] == second


def test_push_waits_for_the_forge_queue_before_observing_branch(monkeypatch, repository):
    from agensh_factory import forge as adapter
    from agensh_factory import stack

    order = []

    def dispatch(*args, **kwargs):
        assert args == (
            "exec",
            "-u",
            "git",
            "owned-container",
            "gitea",
            "manager",
            "flush-queues",
            "--timeout",
            "15s",
        )
        order.append("flush")
        return "Flushed"

    monkeypatch.setattr(stack, "docker", dispatch)
    monkeypatch.setattr(adapter, "remote_git", lambda *args, **kwargs: order.append("push"))
    repo = Forge(
        "http://127.0.0.1:1000",
        {"username": "fixture"},
        None,
        after_push=lambda: stack.flush_queues("owned-container"),
    )
    monkeypatch.setattr(repo, "head", lambda *args: order.append("observed") or "a" * 40)
    repo.push(repository, "a" * 40, "topic")
    assert order == ["push", "flush", "observed"]
    monkeypatch.setattr(stack, "docker", lambda *args, **kwargs: "Flushing")
    with pytest.raises(Rejected):
        repo.push(repository, "a" * 40, "topic")
    assert order[-1] == "push"
    with pytest.raises(Rejected):
        Forge(repo.origin, repo.owner, None).push(repository, "b" * 40, "topic")
    assert order.count("push") == 2
