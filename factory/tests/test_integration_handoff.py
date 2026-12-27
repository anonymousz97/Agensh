"""An approved contributing Developer may fix a read-only join, never a read-only reviewer's session."""

import pytest
from sqlalchemy import select
from test_agents import configure
from test_parallel_plan import roots
from test_plans import project_path, proposed
from test_verification import FAIL, implement, verify
from test_verification import worker as worker

from agensh_factory import questions, verification
from agensh_factory.gitops import git, mirror_path, resolve, workspace
from agensh_factory.models import Attempt, Event, Project, Run, Task, WorkPlan
from agensh_factory.scheduler import Admission


def join_plan(client, project, worker, *, route=False):
    configure(client, project, profiles={"tester": {"permissions": "read-only"}}).raise_for_status()
    run, url, body = proposed(client, project, workflow="parallel", workers=2)
    with worker.sessions.begin() as db:
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        db.get(Attempt, body["proposal_id"]).base_sha = resolve(mirror, "main")
    for index, step in enumerate(body["steps"]):
        step["role"] = "tester" if index == 2 else "developer"
    assert "tester" in client.get(url).json()["repair_readers"]
    if route:
        body["repair_integration"] = True
    response = client.post(url + "/approve", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["repair_integration"] is route
    assert client.post(url + "/approve", json=body).status_code == 200
    assert client.post(url + "/approve", json={**body, "repair_integration": not route}).status_code == 409
    key, parents = roots(worker)
    with worker.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert (
            row.id == key and row.agent_role == "tester" and row.agent_profile["permissions"] == "read-only"
        )
        repo = db.get(Project, row.project_id)
        path, base, branch = workspace(worker.settings, repo, row)
        row.base_sha, row.branch = base, branch
        row.native_session = "integrator-" + row.id
        row.head_sha = resolve(path, "HEAD")
        git(path, "push", str(mirror), f"HEAD:refs/heads/{branch}")
        row.checks = [
            dict(head_sha=row.head_sha, command=c, exit_code=0, output="passed") for c in repo.checks
        ]
        verification.publish(worker, db, row, repo, db.get(Run, row.run_id))
        db.flush()
        assert row.status == "tested"
    return url, mirror, row, parents


def finish(client, project, worker, mirror, source, parents, *, drift=None):
    with worker.sessions.begin() as db:
        [child] = db.scalars(select(Attempt).where(Attempt.status == "queued"))
        assert child.agent_role == "developer" and child.agent_profile["permissions"] == "workspace-write"
        flow = child.flow
        assert flow["kind"] == "qa_fix" and flow["round"] == 1 and flow["head_sha"] == source.head_sha
        assert flow["writer_id"] in [p.flow["source_id"] for p in parents]
        writer = db.get(Attempt, flow["writer_id"])
        assert child.agent_profile == writer.agent_profile
        assert db.get(Task, child.task_id).agent["role"] == "tester"
        dev = implement(db, worker, "repair for both inputs")
        qa = verify(db, worker)
        assert qa.status == "review" and qa.agent_profile["permissions"] == "read-only"
        assert qa.native_session != dev.native_session and source.native_session != dev.native_session
        assert git(mirror, "merge-base", source.head_sha, dev.head_sha) == source.head_sha
        if drift == "writer":
            dev.flow = {**dev.flow, "writer_id": source.id}
        elif drift == "lost":
            dev.flow = {k: v for k, v in dev.flow.items() if k != "writer_id"}
        elif drift == "finding":
            failed = db.get(Attempt, flow["finding_id"])
            failed.flow = {**failed.flow, "verdict": "pass"}
        elif drift == "reader":
            reader = db.get(Attempt, source.id)
            reader.checks = []
        elif drift == "profile":
            dev.agent_profile = {**dev.agent_profile, "model": "unexpected"}
        elif drift == "approval":
            plan = db.get(WorkPlan, db.get(Task, dev.task_id).plan_id)
            plan.steps = [{k: v for k, v in s.items() if k != "repair_integration"} for s in plan.steps]
    path = project_path(project) + "/attempts/" + qa.id + "/accept"
    decision = client.post(
        path, json=dict(head_sha=qa.head_sha, reason="Reviewed integrated fix after independent retest")
    )
    assert decision.status_code == (409 if drift else 200), decision.text
    assert resolve(mirror, "main") == (source.base_sha if drift else qa.head_sha)


@pytest.mark.parametrize("drift", [None, "writer", "lost", "profile", "approval", "reader", "finding"])
def test_approved_writer_repairs_read_only_join_and_final_owner_revalidates(client, project, worker, drift):
    _, mirror, source, parents = join_plan(client, project, worker, route=True)
    with worker.sessions.begin() as db:
        assert verify(db, worker, FAIL).status == "failed"
    finish(client, project, worker, mirror, source, parents, drift=drift)


def test_existing_plan_can_authorize_a_writer_only_in_a_pending_repair(client, project, worker):
    url, mirror, source, parents = join_plan(client, project, worker)
    with worker.sessions.begin() as db:
        failed = verify(db, worker, FAIL)
        assert failed.status == "question"
        assert not Admission(db, 2).next()
    payload = dict(
        attempt_id=failed.id, answer="Fix only the failed acceptance requirement", repair_integration=True
    )
    assert client.get(url).json()["items"][-1]["can_route_repair"]
    assert client.post(url + "/answers", json={**payload, "repair_integration": False}).status_code == 409
    assert client.get(url).json()["items"][-1]["can_route_repair"]
    for _ in range(2):
        reply = client.post(url + "/answers", json=payload)
        assert reply.status_code == 202, reply.text
        assert reply.json()["repair_integration"] and not reply.json()["items"][-1]["can_route_repair"]
    assert client.post(url + "/answers", json={**payload, "repair_integration": False}).status_code == 409
    finish(client, project, worker, mirror, source, parents)


def test_old_read_only_repair_question_keeps_same_pin_and_round(client, project, worker):
    url, mirror, source, parents = join_plan(client, project, worker)
    with worker.sessions.begin() as db:
        # A pre-upgrade QA handoff has already queued the read-only repair.
        failed = verify(db, worker, FAIL)
        if failed.status == "question":
            task = db.get(Task, failed.task_id)
            task.plan_dialogue = []
            failed.status = "failed"
            task.status = "failed"
            verification.schedule(
                db,
                worker.settings,
                db.get(Project, source.project_id),
                task,
                db.get(Run, source.run_id),
                failed,
                (source.agent_role, source.agent_profile),
                dict(
                    kind="qa_fix",
                    source_id=source.id,
                    base_sha=source.base_sha,
                    head_sha=source.head_sha,
                    tester_id=failed.id,
                    feedback=failed.flow["feedback"],
                    round=1,
                    continued=False,
                ),
                failed.requested_by,
                "prior-read-only-repair",
            )
            db.flush()
        blocked = Admission(db, 2).next()
        task = db.get(Task, blocked.task_id)
        assert blocked.agent_profile["permissions"] == "read-only"
        worker.finish(db, blocked, questions.store(db, task, blocked, "Can a Developer repair this?"))
    payload = dict(attempt_id=blocked.id, answer="Use the contributing Developer", repair_integration=True)
    assert client.post(url + "/answers", json=payload).status_code == 202
    finish(client, project, worker, mirror, source, parents)


def test_delegation_keeps_original_finding_and_budget_across_retests(client, project, worker):
    url, mirror, source, parents = join_plan(client, project, worker, route=True)
    with worker.sessions.begin() as db:
        finding = verify(db, worker, FAIL)
        assert finding.status == "failed"
        head = source.head_sha
        for i in (1, 2):
            dev = implement(db, worker, f"repair {i}")
            assert dev.flow["round"] == i and dev.flow["head_sha"] == head
            assert dev.flow["finding_id"] == finding.id
            assert dev.flow["writer_id"] == parents[0].flow["source_id"]
            assert not dev.flow["continued"]
            receipt = db.scalar(
                select(Event.detail).where(Event.attempt_id == dev.id, Event.kind == "verification.queued")
            )
            assert receipt["finding_id"] == finding.id and receipt["writer_id"] == dev.flow["writer_id"]
            head = dev.head_sha
            qa = verify(db, worker, FAIL)
            assert qa.status == ("failed" if i == 1 else "question")
        assert not Admission(db, 2).next()
    assert not client.get(url).json()["items"][-1]["can_route_repair"]
    body = dict(attempt_id=qa.id, answer="Cover the existing case in both modules")
    assert client.post(url + "/answers", json={**body, "repair_integration": True}).status_code == 409
    assert client.post(url + "/answers", json=body).status_code == 202
    with worker.sessions.begin() as db:
        dev = implement(db, worker, "guided repair")
        assert dev.flow["continued"] and dev.flow["round"] == 2 and dev.flow["head_sha"] == head
        assert dev.flow["finding_id"] == finding.id
        assert verify(db, worker).status == "review"
    assert resolve(mirror, "main") == source.base_sha


def test_writer_policy_change_cannot_silently_select_a_new_profile(client, project, worker):
    _, mirror, source, _ = join_plan(client, project, worker, route=True)
    configure(
        client, project, version=1, profiles={"developer": {"permissions": "read-only"}}
    ).raise_for_status()
    with worker.sessions.begin() as db:
        qa = verify(db, worker, FAIL)
        assert qa.status == "failed" and "profile changed" in qa.error
        assert not Admission(db, 2).next()
    assert resolve(mirror, "main") == source.base_sha


def test_grant_requires_eligible_approved_roles_and_permissions(client, project, worker):
    _, url, payload = proposed(client, project, workflow="parallel", workers=2)
    with worker.sessions.begin() as db:
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        db.get(Attempt, payload["proposal_id"]).base_sha = resolve(mirror, "main")
    payload["repair_integration"] = True
    for step in payload["steps"]:
        step["role"] = "tester"
    assert client.post(url + "/approve", json=payload).status_code == 409
    payload["steps"][0]["role"] = "developer"
    configure(client, project, profiles={"tester": {"permissions": "workspace-write"}}).raise_for_status()
    assert "tester" not in client.get(url).json()["repair_readers"]
    assert client.post(url + "/approve", json=payload).status_code == 409
    payload["steps"][-1]["role"] = "developer"
    assert client.post(url + "/approve", json=payload).status_code == 409
    assert client.get(url).json()["state"] == "review"


@pytest.mark.parametrize("still_failing", [False, True])
def test_operator_can_recheck_a_pinned_findings_question_without_granting_write_access(
    client, project, worker, still_failing
):
    url, mirror, source, _ = join_plan(client, project, worker)
    with worker.sessions.begin() as db:
        finding = verify(db, worker, FAIL)
        assert finding.status == "question"
    item = client.get(url).json()["items"][-1]
    assert item["can_reverify"] and item["can_route_repair"]
    body = dict(attempt_id=finding.id, answer="Evaluate the fresh independent evidence", reverify=True)
    assert client.post(url + "/answers", json={**body, "repair_integration": True}).status_code == 409
    for _ in range(2):
        result = client.post(url + "/answers", json=body)
        assert result.status_code == 202
        assert not result.json()["repair_integration"]
    assert client.post(url + "/answers", json={**body, "reverify": False}).status_code == 409
    with worker.sessions.begin() as db:
        [row] = db.scalars(select(Attempt).where(Attempt.status == "queued"))
        assert row.flow["recheck_id"] == finding.id and row.flow["round"] == 0
        assert row.flow["source_id"] == source.id and row.flow["head_sha"] == source.head_sha
        assert row.agent_role == "tester" and row.agent_profile["permissions"] == "read-only"
        assert row.agent_profile == finding.agent_profile and "verdict" not in row.flow
        qa = verify(db, worker, FAIL) if still_failing else verify(db, worker)
        assert qa.status == ("question" if still_failing else "review")
        assert db.get(Attempt, finding.id).flow["verdict"] == "fail"
        assert not Admission(db, 2).next()
    assert resolve(mirror, "main") == source.base_sha
