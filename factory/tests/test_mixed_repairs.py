"""Tester reports and runner failures share a single repair counter and question."""

import pytest
from sqlalchemy import select
from test_integrated_plan import integrated
from test_plans import project_path
from test_revision import candidate
from test_verification import FAIL, implement, start, verify
from test_verification import worker as worker

from agensh_factory import repairs
from agensh_factory.models import Attempt, Project, Run, Task
from agensh_factory.scheduler import Admission


@pytest.mark.parametrize("planned,close", [(False, False), (False, True), (True, False)])
def test_runner_failure_on_second_tester_fix_can_be_answered_or_closed(
    client, project, worker, planned, close
):
    if planned:
        _, plan_url = integrated(client, project, worker)
    else:
        start(client, project)
    with worker.sessions.begin() as db:
        for n in range(2):
            implement(db, worker, text=f"version {n}")
            assert verify(db, worker, FAIL).status == "failed"
        row = Admission(db, 2).next()
        assert row.flow["kind"] == "qa_fix" and row.flow["round"] == repairs.LIMIT
        project_row = db.get(Project, project["id"])
        run = db.get(Run, row.run_id)
        task = db.get(Task, row.task_id)
        row.native_session = "author-" + row.id
        head = candidate(db, worker.settings, row, "broken final check")
        row.checks = [{**c, "exit_code": 1} for c in row.checks]
        assert repairs.eligible(row, task, row.checks, run.checks, row.base_sha, head)
        repairs.after_checks(worker, db, row, project_row, run, repairable=True)
        assert row.status == task.status == "question"
        assert not db.scalar(select(Attempt.id).where(Attempt.status == "queued"))
    feed = "/api/pending-plan-questions"
    [question] = client.get(feed).raise_for_status().json()["questions"]
    assert question["kind"] == "repair" and question["attempt_id"] == row.id
    url = project_path(project) + "/attempts/" + row.id
    if close:
        client.post(url + "/cancel", json={}).raise_for_status()
        assert client.get(url).json()["status"] == "cancelled"
        assert not client.get(feed).json()["questions"]
        return
    details = client.get(url + "/repair-question").raise_for_status().json()
    assert details["head_sha"] == head and not details["blocked"]
    assert details["failures"][0]["exit_code"] == 1
    summary = client.get(url).raise_for_status().json()
    assert summary["repair_waiting"] and not summary["question_waiting"]
    body = {"answer": "Keep the Sunday rule and fix the runner failure", "attempt_id": row.id}
    path = plan_url + "/answers" if planned else url + "/repair-question"
    for _ in range(2):
        client.post(path, json=body).raise_for_status()
    assert not client.get(feed).json()["questions"]
    with worker.sessions.begin() as db:
        [child] = list(db.scalars(select(Attempt).where(Attempt.status == "queued")))
        assert child.repair["continued"] and child.repair["round"] == 2
        assert child.repair["head_sha"] == head and child.independent_qa
        prompt = repairs.prompt_context(
            db,
            worker.settings,
            db.get(Project, project["id"]),
            db.get(Task, row.task_id),
            db.get(Run, row.run_id),
            child,
        )
        assert body["answer"] in prompt
        dev = implement(db, worker, "finally fixed")
        assert child.id == dev.id
        qa = verify(db, worker)
        assert qa.head_sha == dev.head_sha and qa.status == ("staged" if planned else "review")


def test_guided_verification_stops_again_on_new_runner_failure(client, project, worker):
    start(client, project)
    with worker.sessions.begin() as db:
        for n in range(3):
            implement(db, worker, text=f"version {n}")
            last = verify(db, worker, FAIL)
        assert last.status == "question"
    root = project_path(project) + "/attempts/"
    client.post(
        root + last.id + "/question", json=dict(attempt_id=last.id, answer="Apply the Sunday rule")
    ).raise_for_status()
    with worker.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row.flow["kind"] == "qa_fix" and row.flow["continued"]
        project_row = db.get(Project, project["id"])
        run = db.get(Run, row.run_id)
        task = db.get(Task, row.task_id)
        row.native_session = "author-" + row.id
        candidate(db, worker.settings, row, "still missing a check")
        row.checks = [{**c, "exit_code": 1} for c in row.checks]
        repairs.after_checks(worker, db, row, project_row, run, repairable=True)
        assert row.status == task.status == "question"
        assert not db.scalar(select(Attempt.id).where(Attempt.status == "queued"))
    url = root + row.id + "/repair-question"
    assert "lượt sửa theo chỉ dẫn" in client.get(url).raise_for_status().json()["question"]
    for _ in range(2):
        client.post(
            url, json=dict(attempt_id=row.id, answer="Resolve this specific remaining test")
        ).raise_for_status()
    with worker.sessions.begin() as db:
        [child] = list(db.scalars(select(Attempt).where(Attempt.status == "queued")))
        assert child.repair["continued"] and child.repair["round"] == 2
        assert child.repair["head_sha"] == row.head_sha


@pytest.mark.parametrize("origin", ["qa_fix", "repair"])
@pytest.mark.parametrize("interruption", ["recovered", "changed", "failed", "stale"])
def test_explicit_retry_preserves_interrupted_repair_round_and_source(
    client, project, worker, origin, interruption
):
    from agensh_factory.gitops import git, mirror_path
    from agensh_factory.leases import fence
    from agensh_factory.recovery import recover_attempt

    start(client, project)
    with worker.sessions.begin() as db:
        repo = db.get(Project, project["id"])
        mirror = mirror_path(worker.settings, repo)
        if origin == "qa_fix":
            source = implement(db, worker)
            verify(db, worker, FAIL)
        else:
            source = Admission(db, 2).next()
            source.native_session = "author-" + source.id
            candidate(db, worker.settings, source)
            source.checks = [{**c, "exit_code": 1} for c in source.checks]
            repairs.after_checks(worker, db, source, repo, db.get(Run, source.run_id), repairable=True)
            db.flush()
        row = Admission(db, 2).next()
        assert (row.flow or row.repair)["round"] == 1
        link = project_path(project) + "/attempts/" + row.id
        if interruption == "failed":
            worker.finish(db, row, "failed")
        else:
            fence(db, row, "Mac suspended during the session")
    if interruption != "failed":
        with worker.sessions.begin() as db:
            recover_attempt(db, worker.settings, row.id, "Stopped receiver, unchanged checkout", True)
            if interruption == "changed":
                db.get(Task, row.task_id).version += 1
        if interruption == "stale":
            git(mirror, "update-ref", "refs/heads/" + source.branch, source.base_sha)
    current = client.get(link).raise_for_status().json()
    body = dict(version=current["command"]["retry_version"], idempotency_key="restart-confirmed-fix")
    if interruption == "changed":
        assert current["retry_requires_fresh"] and not current["retry_stage"]
        assert client.post(link + "/retry", json=body).status_code == 409
        return
    assert current["retry_stage"] == origin
    if interruption == "stale":
        assert client.post(link + "/retry", json=body).status_code == 409
        return
    result = client.post(link + "/retry", json=body).raise_for_status().json()
    assert client.post(link + "/retry", json=body).json()["id"] == result["id"]
    assert client.post(link + "/retry", json={**body, "fresh": True}).status_code == 409
    with worker.sessions.begin() as db:
        new = db.get(Attempt, result["id"])
        pin = new.flow or new.repair
        assert new.agent_profile == row.agent_profile and new.agent_role == row.agent_role
        assert pin["round"] == 1 and pin["source_id"] == source.id and pin["head_sha"] == source.head_sha
        assert new.id == implement(db, worker, "resumed work").id
        assert verify(db, worker).status == "review"
