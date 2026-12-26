"""Pinned review feedback should survive retry, but never amend the user's branch."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import task
from test_plans import open_run, project_path
from test_runs import dispatch_run

from agensh_factory.assignment import instructions
from agensh_factory.gitops import git, mirror_path, resolve, workspace
from agensh_factory.models import Attempt, Project, Task
from agensh_factory.runner import Runner
from agensh_factory.scheduler import Admission

REASON = "Confirmed Friday. Keep the prior work and cover Sunday too."


def candidate(db, settings, row, text="first draft", filename="change.txt"):
    project = db.get(Project, row.project_id)
    directory, base, branch = workspace(settings, project, row)
    (directory / filename).write_text(text)
    git(directory, "add", filename)
    git(directory, "commit", "-qm", "First candidate")
    head = resolve(directory, "HEAD")
    row.base_sha, row.head_sha, row.branch = base, head, branch
    git(directory, "push", str(mirror_path(settings, project)), f"{head}:refs/heads/{branch}")
    row.checks = [dict(head_sha=head, command=c, exit_code=0, output="passed") for c in project.checks]
    return head


def submitted(client, project, settings):
    run = open_run(client, project)
    item = task(client, project, agent={"role": "developer"})
    cmd = dispatch_run(client, project, run, item).raise_for_status().json()
    with client.app.state.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row.id == cmd["id"]
        head = candidate(db, settings, row)
        Runner.finish(None, db, row, "review")
    return project_path(project) + "/attempts/" + cmd["id"], dict(head_sha=head, reason=REASON)


def test_reject_and_retry_carries_exact_commit_and_feedback(client, project, settings, repository):
    url, decision = submitted(client, project, settings)
    rejected = client.post(url + "/reject", json=decision).raise_for_status().json()
    version = client.get(url).json()["command"]["retry_version"]
    payload = dict(version=version, idempotency_key="carry-previous-work")
    child = client.post(url + "/retry", json=payload).raise_for_status().json()
    assert child["flow"]["kind"] == "revision" and child["flow"]["source_id"] == rejected["id"]
    assert client.post(url + "/retry", json=payload).json()["id"] == child["id"]
    assert client.post(url + "/retry", json={**payload, "fresh": True}).status_code == 409
    with client.app.state.sessions.begin() as db:
        row = Admission(db, 2).next()
        fresh, base, _ = workspace(settings, db.get(Project, project["id"]), row)
        assert resolve(fresh, "HEAD") == decision["head_sha"] and base == rejected["base_sha"]
        assert (fresh / "change.txt").read_text() == "first draft"
        prompt = instructions(settings, row, db.get(Task, row.task_id), checkout=fresh, base=base)
        assert REASON in prompt and decision["head_sha"] in prompt
        assert (
            row.agent_role == "developer"
            and row.agent_profile == db.get(Attempt, rejected["id"]).agent_profile
        )
    assert not (repository / "change.txt").exists()


def test_owner_can_request_changes_and_assign_atomically(client, project, settings):
    url, decision = submitted(client, project, settings)
    data = {**decision, "revision": True}
    with ThreadPoolExecutor(2) as threads:
        responses = list(threads.map(lambda _: client.post(url + "/reject", json=data), range(2)))
    assert all(r.is_success for r in responses)
    assert responses[0].json()["id"] == responses[1].json()["id"]
    assert responses[0].json()["status"] == "queued"
    assert client.post(url + "/reject", json={**data, "reason": "Different reason"}).status_code == 409
    assert len(client.get(project_path(project) + "/attempts").json()) == 2
    assert client.post(url + "/accept", json=decision).status_code == 409


@pytest.mark.parametrize("drift", ["base", "head", "policy"])
def test_stale_revision_requires_deliberate_fresh_checkout(client, project, settings, drift):
    url, decision = submitted(client, project, settings)
    item = client.post(url + "/reject", json=decision).raise_for_status().json()
    with client.app.state.sessions.begin() as db:
        p = db.get(Project, project["id"])
        if drift == "policy":
            from agensh_factory.models import Run

            db.get(Run, item["run_id"]).checks = [["python3", "-V"]]
        else:
            mirror = mirror_path(settings, p)
            if drift == "base":
                git(mirror, "update-ref", "refs/heads/main", item["head_sha"])
            else:
                git(mirror, "update-ref", "refs/heads/" + item["branch"], item["base_sha"])
    version = client.get(url).json()["command"]["retry_version"]
    payload = dict(version=version, idempotency_key="stale-revision-retry")
    assert client.post(url + "/retry", json=payload).status_code == 409
    fresh = client.post(url + "/retry", json={**payload, "fresh": True}).raise_for_status().json()
    assert not fresh["flow"]


def test_task_changed_after_rejection_requires_a_fresh_assignment(client, project, settings):
    url, decision = submitted(client, project, settings)
    item = client.post(url + "/reject", json=decision).raise_for_status().json()
    task_url = project_path(project) + "/tasks/" + item["task_id"]
    task = client.get(task_url).raise_for_status().json()
    updated = (
        client.put(
            task_url,
            json={
                "title": "Replace the original feature",
                "criteria": "Generate a completely different report",
                "agent": {"role": "helper"},
                "version": task["version"],
            },
        )
        .raise_for_status()
        .json()
    )
    request = dict(version=updated["version"], idempotency_key="do-not-reuse-an-obsolete-role")
    assert client.post(url + "/retry", json=request).status_code == 409
    fresh = client.post(url + "/retry", json={**request, "fresh": True}).raise_for_status().json()
    assert fresh["agent_role"] == "helper" and fresh["flow"] is None
