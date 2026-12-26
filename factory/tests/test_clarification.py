"""Exercise actual assignment, audit, answer and lease boundaries with public responses."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import task
from test_auth import member
from test_plans import open_run, project_path, start_plan
from test_runs import dispatch_run

from agensh_factory import plans
from agensh_factory.assignment import instructions
from agensh_factory.evidence import index
from agensh_factory.models import Attempt, Run, Task
from agensh_factory.runner import Runner
from agensh_factory.scheduler import Admission


def direct(client, project, **kwargs):
    run = open_run(client, project)
    item = task(client, project, **kwargs)
    row = dispatch_run(client, project, run, item).raise_for_status().json()
    return project_path(project) + "/attempts/" + row["id"], item, row


def respond(client, text, *, unchanged=False):
    with client.app.state.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row
        row.base_sha = "b" * 40
        index(db, row, agent_text=text)
        state = plans.receive(db, row, unchanged=unchanged)
        if state:
            Runner.finish(None, db, row, state)
        return state


def test_unplanned_question_reaches_inbox_and_replies_once(client, project, settings):
    peer = member(client)
    route, item, first = direct(client, project, agent={"kind": "feature"})
    assert respond(client, '{"question":"Which weekday?"}') == "question"
    detail = client.get(route).raise_for_status().json()
    assert detail["question_waiting"] and detail["status"] == "question"
    assert not detail["head_sha"] and not detail["checks"] and not detail["slot"]
    feed = "/api/pending-plan-questions"
    [notice] = client.get(feed).json()["questions"]
    assert notice["kind"] == "clarify" and not notice["plan_id"] and notice["task_id"] == item["id"]
    assert "weekday" not in str(notice)
    grant = project_path(project) + "/members/alice"
    client.put(grant, json={"role": "viewer"}).raise_for_status()
    url = route + "/question"
    data = dict(attempt_id=first["id"], answer="Friday only")
    assert peer.get(url).status_code == peer.post(url, json=data).status_code == 403
    assert not peer.get(feed).json()["questions"]
    client.put(grant, json={"role": "operator"}).raise_for_status()
    assert peer.get(url).json()["question"] == "Which weekday?"
    assert peer.post(url, json={**data, "attempt_id": "c" * 32}).status_code == 409
    assert peer.post(url, json={**data, "answer": "secret=abc"}).status_code == 422
    with ThreadPoolExecutor(2) as threads:
        results = list(threads.map(lambda _: peer.post(url, json=data), range(2)))
    assert [r.status_code for r in results] == [202, 202]
    assert results[0].json() == results[1].json()
    assert peer.post(url, json={**data, "answer": "Tuesday"}).status_code == 409
    assert client.get(url).status_code == 409
    assert not client.get(feed).json()["questions"]
    assert not client.get(route).json()["question_waiting"]
    assert len(client.get(project_path(project) + "/attempts").json()) == 2
    with client.app.state.sessions.begin() as db:
        row = Admission(db, 1).next()
        assert (
            row
            and row.task_id == item["id"]
            and row.requested_by == "alice"
            and row.run_id == first["run_id"]
        )
        assert row.agent_profile == db.get(Attempt, first["id"]).agent_profile
        prompt = instructions(settings, row, db.get(Task, item["id"]))
        assert "Which weekday?" in prompt and data["answer"] in prompt
        assert "depends_on" not in prompt


@pytest.mark.parametrize("reply", ["Done", "Please confirm Friday?", '{"question":"Confirm?"}'])
def test_no_change_feature_cannot_be_reviewed_and_can_close(client, project, reply):
    route, item, first = direct(client, project, agent={"kind": "feature"})
    assert respond(client, reply, unchanged=True) == "question"
    assert client.get(route + "/question").json()["question"]
    assert client.post(route + "/cancel", json={}).json()["status"] == "cancelled"
    assert (
        client.post(route + "/question", json={"attempt_id": first["id"], "answer": "Friday"}).status_code
        == 409
    )
    assert client.get(project_path(project) + "/tasks/" + item["id"]).json()["status"] == "cancelled"


def test_no_change_research_is_allowed_and_normal_output_cannot_authorize_work(client, project):
    direct(client, project, agent={"kind": "research"})
    assert respond(client, "Read-only analysis completed.", unchanged=True) is None


@pytest.mark.parametrize("stale", ["version", "stopped"])
def test_question_cannot_revive_stale_assignment(client, project, stale):
    path, item, row = direct(client, project)
    assert respond(client, '{"question":"Which day?"}') == "question"
    with client.app.state.sessions.begin() as db:
        if stale == "version":
            db.get(Task, item["id"]).version += 1
        else:
            db.get(Run, row["run_id"]).state = "stopped"
    assert not client.get("/api/pending-plan-questions").json()["questions"]
    assert (
        client.post(path + "/question", json={"attempt_id": row["id"], "answer": "Friday"}).status_code == 409
    )


def test_malformed_plan_has_one_bounded_read_only_retry_then_asks(client, project, settings):
    _, path, plan = start_plan(client, project)
    runner = Runner(settings)
    try:
        for state in ("failed", "question"):
            with runner.sessions.begin() as db:
                a = Admission(db, 1).next()
                assert a.agent_role == "planner" and a.agent_profile["permissions"] == "read-only"
                if state == "question":
                    assert "invalid format" in instructions(settings, a, db.get(Task, a.task_id))
                index(db, a, agent_text='untrusted text {"summary":"must never be authorized"}')
                assert plans.consume(runner, db, a, unchanged=True)
                assert a.status == state and a.slot is None
        assert len(client.get(project_path(project) + "/attempts").json()) == 2
        detail = client.get(path).json()
        assert not detail["steps"] and detail["state"] == "planning"
        assert "untrusted" not in str(detail["items"][0]["dialogue"])
        assert len(client.get("/api/pending-plan-questions").json()["questions"]) == 1
    finally:
        runner.pool.shutdown()
        runner.engine.dispose()


@pytest.mark.parametrize("when", ["queued", "claimed"])
@pytest.mark.parametrize("restriction", ["member", "model"])
def test_answer_rechecks_access_before_spending(client, project, settings, when, restriction):
    from sqlalchemy import select
    from test_agents import configure

    from agensh_factory.runner import Cancelled

    peer = member(client)
    grant = project_path(project) + "/members/alice"
    client.put(grant, json={"role": "operator"}).raise_for_status()
    configure(client, profiles={"main": {"model": "pinned-agent"}}).raise_for_status()
    path, item, first = direct(client, project, agent={"role": "main"})
    assert respond(client, '{"question":"Which day?"}') == "question"
    peer.post(path + "/question", json={"attempt_id": first["id"], "answer": "Friday"}).raise_for_status()
    worker = Runner(settings)
    try:
        with worker.sessions.begin() as db:
            row = db.scalar(select(Attempt).where(Attempt.status == "queued"))
            assert row and row.agent_profile["model"] == "pinned-agent"
            aid = row.id
            if when == "claimed":
                assert Admission(db, 1, settings).next().id == aid
        if restriction == "member":
            client.put(grant, json={"role": "viewer"}).raise_for_status()
        else:
            configure(client, version=1, disabled_models=["pinned-agent"]).raise_for_status()
        with worker.sessions.begin() as db:
            row = db.get(Attempt, aid)
            if when == "queued":
                assert Admission(db, 1, settings).next() is None
                assert row.cancel_requested and not row.reservation_tokens
            else:
                with pytest.raises(Cancelled):
                    worker.authorize_agent(db, row, db.get(Run, row.run_id))
            assert not row.native_session
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()


def test_archived_question_must_not_authorize_a_new_run(client, project, settings):
    from agensh_factory.restore_state import hold

    route, item, row = direct(client, project)
    assert respond(client, '{"question":"Which day?"}') == "question"
    with client.app.state.sessions.begin() as db:
        hold(db, settings, {"id": "archive", "projects": {project["id"]: {"base": "main", "head": "b" * 40}}})
        assert db.get(Attempt, row["id"]).status == "cancelled"
        assert db.get(Task, item["id"]).status == "cancelled"
    assert client.get(route + "/question").status_code == 409


def test_empty_report_cannot_pass_as_completed_research(client, project):
    direct(client, project, agent={"kind": "research"})
    assert respond(client, None, unchanged=True) == "question"


def test_superseded_plan_question_cannot_be_resumed(client, project):
    from test_plans import conclude, start_plan

    from agensh_factory.models import Task

    _, path, plan = start_plan(client, project)
    first = plan["items"][0]
    conclude(client, plan, '{"question":"Monday or Friday?"}')
    with client.app.state.sessions.begin() as db:
        db.get(Task, first["id"]).version += 1
    assert client.get("/api/pending-plan-questions").json()["questions"] == []
    data = {"attempt_id": first["attempt_id"], "answer": "Friday"}
    assert client.post(path + "/answers", json=data).status_code == 409
