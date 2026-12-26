"""One approved local plan may stage work, but only one owner decision moves the mirror."""

import pytest
from sqlalchemy import select
from test_plans import project_path, proposed
from test_revision import candidate
from test_verification import implement, verify
from test_verification import worker as worker

from agensh_factory import verification
from agensh_factory.assignment import instructions
from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Attempt, Project, Run, Task, WorkPlan
from agensh_factory.plans import advance
from agensh_factory.scheduler import Admission


def integrated(client, project, worker):
    run, url, body = proposed(client, project, workflow="integrated", workers=2)
    with worker.sessions.begin() as db:
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        db.get(Attempt, body["proposal_id"]).base_sha = resolve(mirror, "main")
    result = client.post(url + "/approve", json=body).raise_for_status().json()
    assert [x["status"] for x in result["items"][1:]] == ["assigned", "backlog", "backlog"]
    assert result["workflow"] == "integrated"
    return run, url


def step(worker, number, before=None):
    with worker.sessions.begin() as db:
        dev = implement(db, worker, text=str(number), filename=f"step-{number}.txt")
        if before:
            assert dev.flow["kind"] == "stage" and dev.flow["source_id"] == before
            assert dev.flow["head_sha"] == db.get(Attempt, before).head_sha
        qa = verify(db, worker)
        task = db.get(Task, qa.task_id)
        assert task.plan_step == number
        assert not task.accepted_attempt_id
        assert task.status == qa.status == ("staged" if number < 3 else "review")
        assert task.staged_attempt_id == (qa.id if number < 3 else None)
        mirror = mirror_path(worker.settings, db.get(Project, qa.project_id))
        assert resolve(mirror, "main") == dev.base_sha
        for i in range(1, number + 1):
            assert git(mirror, "show", f"{qa.head_sha}:step-{i}.txt") == str(i)
        advance(db, worker.settings)
        db.flush()
        advance(db, worker.settings)
        db.flush()
        assert len(list(db.scalars(select(Attempt).where(Attempt.status == "queued")))) == int(number < 3)
        return qa.id, qa.head_sha


def test_stage_three_steps_and_accept_only_the_verified_tip(client, project, worker, repository):
    run, url = integrated(client, project, worker)
    dest = project_path(project) + "/attempts/"
    one, first = step(worker, 1)
    decision = dict(head_sha=first, reason="Ready for the entire change")
    assert client.post(dest + one + "/accept", json=decision).status_code == 409
    assert client.post(dest + one + "/reject", json={**decision, "revision": True}).status_code == 409
    two, _ = step(worker, 2, one)
    for params in ({"status": "staged"}, {"run_id": run["id"], "status": "staged"}):
        listing = (
            client.get(project_path(project) + "/progress/page", params=params).raise_for_status().json()
        )
        assert {entry["attempt_id"] for entry in listing["items"]} == {one, two}
        assert all(not entry["reviewer"] for entry in listing["items"])
    plan = client.get(url).json()
    assert [i["status"] for i in plan["items"][1:]] == ["staged", "staged", "assigned"]
    tasks = {
        t["id"]: t
        for t in client.get(project_path(project) + "/tasks/page?with_delivery=true").json()["items"]
    }
    assert tasks[plan["items"][-1]["id"]]["blocked_by"] == []
    three, tip = step(worker, 3, two)
    assert client.post(dest + three + "/accept", json=decision).status_code == 409
    accepted = (
        client.post(dest + three + "/accept", json={**decision, "head_sha": tip}).raise_for_status().json()
    )
    assert accepted["status"] == "accepted"
    plan = client.get(url).json()
    assert plan["state"] == "completed"
    assert [i["status"] for i in plan["items"][1:]] == ["done"] * 3
    with worker.sessions.begin() as db:
        assert resolve(mirror_path(worker.settings, db.get(Project, project["id"])), "main") == tip
        for key in (one, two, three):
            a = db.get(Attempt, key)
            assert a.status == "accepted" and db.get(Task, a.task_id).accepted_attempt_id == key
            assert a.review["actor"] == "operator" and a.review["head_sha"] == a.head_sha
            assert a.review["integration_id"] == three
    assert not (repository / "step-1.txt").exists()


def test_final_revision_preserves_staged_work_and_requires_new_verification(
    client, project, worker, repository
):
    run, plan_url = integrated(client, project, worker)
    attempts = project_path(project) + "/attempts/"
    one, _ = step(worker, 1)
    two, _ = step(worker, 2, one)
    old, old_head = step(worker, 3, two)
    feedback = "Preserve the three steps and add the missing Sunday case."
    request = dict(head_sha=old_head, reason=feedback, revision=True)
    old_url = attempts + old
    old_detail = client.get(old_url).raise_for_status().json()
    assert old_detail["can_revise"]
    child = client.post(old_url + "/reject", json=request).raise_for_status().json()
    assert client.post(old_url + "/reject", json=request).raise_for_status().json()["id"] == child["id"]
    assert child["status"] == "queued" and child["independent_qa"]
    assert (child["run_id"], child["task_id"]) == (run["id"], old_detail["task_id"])
    assert child["flow"]["kind"] == "revision" and child["flow"]["source_id"] == old

    with worker.sessions.begin() as db:
        original = db.get(Attempt, old_detail["flow"]["source_id"])
        rejected = db.get(Attempt, old)
        assert rejected.status == "rejected" and rejected.review["reason"] == feedback
        local_project = db.get(Project, project["id"])
        mirror = mirror_path(worker.settings, local_project)
        base = original.base_sha
        assert resolve(mirror, "main") == base
        for key in (one, two):
            staged = db.get(Attempt, key)
            task = db.get(Task, staged.task_id)
            assert staged.status == task.status == "staged"
            assert task.staged_attempt_id == key and task.accepted_attempt_id is None

        revised = Admission(db, 2).next()
        assert revised and revised.id == child["id"]
        assert (revised.agent_role, revised.runtime, revised.agent_profile) == (
            original.agent_role,
            original.runtime,
            original.agent_profile,
        )
        prompt = instructions(worker.settings, revised, db.get(Task, revised.task_id))
        assert feedback in prompt and old_head in prompt
        revised.native_session = "author-" + revised.id
        head = candidate(db, worker.settings, revised, text="Sunday covered", filename="sunday.txt")
        assert git(mirror, "rev-parse", head + "^") == old_head
        verification.publish(worker, db, revised, local_project, db.get(Run, run["id"]))
        assert revised.status == "tested"

    decision = dict(head_sha=head, reason="The Sunday case is covered")
    assert client.post(old_url + "/accept", json={**decision, "head_sha": old_head}).status_code == 409
    assert client.post(attempts + child["id"] + "/accept", json=decision).status_code == 409
    plan = client.get(plan_url).raise_for_status().json()
    assert plan["state"] == "running"
    assert [item["status"] for item in plan["items"][1:]] == ["staged", "staged", "assigned"]
    assert resolve(mirror, "main") == base

    with worker.sessions.begin() as db:
        qa = verify(db, worker)
        assert qa.id != old and qa.status == "review" and qa.head_sha == head
        assert qa.flow["source_id"] == child["id"] and qa.flow["verdict"] == "pass"
        assert qa.native_session != db.get(Attempt, child["id"]).native_session
        review_url = attempts + qa.id

    assert client.post(review_url + "/accept", json={**decision, "head_sha": old_head}).status_code == 409
    plan = client.get(plan_url).raise_for_status().json()
    assert plan["state"] == "running"
    assert [item["status"] for item in plan["items"][1:]] == ["staged", "staged", "review"]
    assert resolve(mirror, "main") == base

    accepted = client.post(review_url + "/accept", json=decision).raise_for_status().json()
    assert accepted["id"] == qa.id
    plan = client.get(plan_url).raise_for_status().json()
    assert plan["state"] == "completed"
    assert [item["status"] for item in plan["items"][1:]] == ["done"] * 3
    assert resolve(mirror, "main") == head
    for i, key in enumerate((one, two, accepted["id"]), 1):
        delivery = client.get(attempts + key).raise_for_status().json()
        assert delivery["task_accepted"] and delivery["review"]["integration_id"] == accepted["id"]
        assert git(mirror, "show", f"main:step-{i}.txt") == str(i)
    assert client.get(old_url).raise_for_status().json()["status"] == "rejected"
    assert git(mirror, "show", "main:sunday.txt") == "Sunday covered"
    assert resolve(repository, "main") == base


@pytest.mark.parametrize("change", ["ref", "checks", "plan", "tester", "policy", "base"])
def test_final_approval_revalidates_the_entire_chain(client, project, worker, change):
    run, url = integrated(client, project, worker)
    first, _ = step(worker, 1)
    second, _ = step(worker, 2, first)
    last, head = step(worker, 3, second)
    with worker.sessions.begin() as db:
        row = db.get(Attempt, first)
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        if change == "ref":
            git(mirror, "update-ref", "refs/heads/" + row.branch, row.base_sha)
        elif change == "base":
            git(mirror, "update-ref", "refs/heads/main", row.head_sha)
        elif change == "checks":
            row.checks = []
        elif change == "tester":
            row.flow = {**row.flow, "verdict": "fail"}
        elif change == "policy":
            db.get(Run, run["id"]).checks = [["false"]]
        elif change == "plan":
            db.get(WorkPlan, db.get(Task, row.task_id).plan_id).state = "discarded"
        before = resolve(mirror, "main")
    status = client.post(
        project_path(project) + "/attempts/" + last + "/accept",
        json=dict(head_sha=head, reason="Check the whole plan"),
    ).status_code
    assert status == 409
    assert resolve(mirror, "main") == before
    with worker.sessions.begin() as db:
        assert db.get(Attempt, first).status == "staged" and db.get(Attempt, last).status == "review"


def test_verified_plan_still_allows_parallel_independent_steps(client, project, worker):
    run, url, body = proposed(client, project, workflow="verified", workers=2)
    plan = client.post(url + "/approve", json=body).raise_for_status().json()
    assert [item["status"] for item in plan["items"][1:]] == ["assigned", "assigned", "backlog"]
    with worker.sessions.begin() as db:
        implement(db, worker)
        assert len(list(db.scalars(select(Attempt).where(Attempt.status == "queued")))) == 2


def test_stale_proposal_is_blocked_before_spending_on_implementation(client, project, worker):
    run, url, body = proposed(client, project, workflow="integrated")
    with worker.sessions.begin() as db:
        db.get(Attempt, body["proposal_id"]).base_sha = "f" * 40
    assert client.post(url + "/approve", json=body).status_code == 409
    assert len(client.get(url).json()["items"]) == 1
    with worker.sessions.begin() as db:
        assert not db.scalar(select(Attempt.id).where(Attempt.status == "queued"))


def test_stage_retry_idempotent(client, project, worker):
    from agensh_factory.scheduler import Admission

    integrated(client, project, worker)
    first, _ = step(worker, 1)
    with worker.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row.flow["source_id"] == first
        worker.finish(db, row, "failed")
        uri = project_path(project) + "/attempts/" + row.id
    version = client.get(uri).json()["command"]["retry_version"]
    request = dict(version=version, idempotency_key="stage-retry")
    child = client.post(uri + "/retry", json=request).raise_for_status().json()
    assert child["flow"]["kind"] == "stage"
    assert client.post(uri + "/retry", json=request).raise_for_status().json()["id"] == child["id"]


def test_restore_holds_staged_tip_and_successor_without_publishing(client, project, worker, tmp_path):
    from dataclasses import replace

    from agensh_factory.backup import backup
    from agensh_factory.backup import verify as verify_archive
    from agensh_factory.db import connect, migrate
    from agensh_factory.models import Control
    from agensh_factory.restore import restore
    from agensh_factory.restore_state import release

    run, _ = integrated(client, project, worker)
    first, head = step(worker, 1)
    with worker.sessions() as db:
        base = db.get(Attempt, first).base_sha
        successor = db.scalar(select(Attempt.id).where(Attempt.status == "queued"))
        assert successor and db.get(Attempt, successor).flow["head_sha"] == head
    archive = tmp_path / "plan-backup"
    backup(worker.settings, worker.sessions, archive)
    manifest = verify_archive(archive)
    dest = tmp_path / "restored-plan"
    dest.mkdir()
    target = replace(worker.settings, data=dest, database_url=f"sqlite:///{dest}/factory.db")
    migrate(target.database_url)
    engine, sessions = connect(target.database_url)
    try:
        restore(target, sessions, archive)
        with sessions.begin() as db:
            assert db.get(Control, 1).paused and db.get(Control, 1).restore_id == manifest["id"]
            assert db.get(Run, run["id"]).state == "stopped"
            mirror = mirror_path(target, db.get(Project, project["id"]))
            saved = db.get(Attempt, first)
            assert saved.head_sha == head == resolve(mirror, saved.branch)
            assert resolve(mirror, "main") == base
            for key in (first, successor):
                row = db.get(Attempt, key)
                assert row.status == "unknown" and row.slot is None
                task = db.get(Task, row.task_id)
                assert task.status == "blocked"
                assert not task.staged_attempt_id and not task.accepted_attempt_id
            assert release(db, target, manifest["id"], "Reviewed old instance", True, True) == 2
        with sessions.begin() as db:
            advance(db, target)
            assert db.get(Control, 1).paused and db.get(Control, 1).restore_id is None
            assert db.get(Attempt, first).status == "failed"
            assert db.get(Attempt, successor).status == "cancelled"
            assert not db.scalar(
                select(Attempt.id).where(Attempt.status.in_(("queued", "running", "accepted")))
            )
            assert resolve(mirror, "main") == base
    finally:
        engine.dispose()
