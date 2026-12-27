"""Plan commands never delegate approval or grant new capabilities to model text."""

from test_auth import member
from test_runs import create_run, dispatch_run

from agensh_factory.models import Run


def open_run(client, project, **kwargs):
    run = create_run(client, project, **{"runtime": "codex", **kwargs})
    with client.app.state.sessions.begin() as db:
        row = db.get(Run, run["id"])
        row.state = row.desired_state = "running"
    return run


def request(run, goal="Make importing transactions reliable"):
    return dict(run_id=run["id"], goal=goal, idempotency_key="one-goal-only")


def project_path(project):
    return f"/api/projects/{project['id']}"


def test_request_charges_only_one_read_only_planner(client, project):
    run = open_run(client, project)
    path = project_path(project)
    payload = request(run)
    result = client.post(path + "/plans", json=payload)
    assert result.status_code == 201, result.text
    plan = result.json()
    assert plan["state"] == "planning" and plan["steps"] == []
    assert client.post(path + "/plans", json=payload).json()["id"] == plan["id"]
    assert client.post(path + "/plans", json={**payload, "goal": "Changed"}).status_code == 409
    assert client.get(path + "/plans/" + plan["id"]).json() == plan
    [planner] = client.get(path + "/tasks").json()
    assert planner["plan_id"] == plan["id"] and planner["plan_step"] == 0
    [attempt] = client.get(path + "/attempts").json()
    assert attempt["agent_role"] == "planner"
    assert attempt["agent_profile"]["permissions"] == "read-only"
    assert attempt["run_id"] == run["id"] and attempt["task_id"] == planner["id"]
    assert attempt["runtime"] == "codex" and attempt["status"] == "queued"
    assert dispatch_run(client, project, run, planner).status_code == 409
    assert client.put(path + "/tasks/" + planner["id"], json=planner).status_code == 409


def test_operator_grants_scoping_and_run_requirements(client, project, repository):
    run = open_run(client, project)
    path = project_path(project)
    other = client.post("/api/projects", json={"name": "Second", "repository": str(repository)}).json()
    payload = request(run)
    assert client.post(path + "/plans", json={**payload, "goal": "   "}).status_code == 422
    assert client.post(path + "/plans", json={**payload, "runtime": "checks"}).status_code == 422
    assert client.post(path + "/plans", json=request(create_run(client, project))).status_code == 409
    assert client.post(project_path(other) + "/plans", json=payload).status_code == 409
    peer = member(client)
    endpoint = path + "/plans"
    assert peer.get(endpoint).status_code == 403
    grant = path + "/members/alice"
    client.put(grant, json={"role": "viewer"}).raise_for_status()
    assert peer.post(endpoint, json=payload).status_code == 403
    client.put(grant, json={"role": "operator"}).raise_for_status()
    created = peer.post(endpoint, json=payload).raise_for_status().json()
    assert peer.get(endpoint + "/" + created["id"]).status_code == 200
    assert peer.get(project_path(other) + "/plans/" + created["id"]).status_code == 403
    assert client.get(project_path(other) + "/plans/" + created["id"]).status_code == 409
    assert client.post(endpoint, json=payload).status_code == 409


def start_plan(client, project, **kwargs):
    run = open_run(client, project, **kwargs)
    path = project_path(project)
    plan = client.post(path + "/plans", json=request(run)).raise_for_status().json()
    return run, path + "/plans/" + plan["id"], plan


def conclude(client, plan, text, position=0):
    """Deliver a final, public response at a leased assignment. No CLI double."""
    from agensh_factory.evidence import index
    from agensh_factory.models import Attempt
    from agensh_factory.plans import receive
    from agensh_factory.runner import Runner
    from agensh_factory.scheduler import Admission

    with client.app.state.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row and row.id == plan["items"][position]["attempt_id"]
        row.base_sha = "b" * 40
        index(db, row, agent_text=text)
        state = receive(db, row)
        assert state in ("planned", "question")
        Runner.finish(None, db, row, state)
        assert db.get(Attempt, row.id).slot is None


def test_asking_releases_the_slot_and_answer_is_replay_safe(client, project, settings):
    from agensh_factory.assignment import instructions
    from agensh_factory.models import Attempt, Task

    run, path, plan = start_plan(client, project)
    first = plan["items"][0]["attempt_id"]
    conclude(client, plan, '{"question":"Which file format should be supported?"}')
    item = client.get(path).json()["items"][0]
    assert item["status"] == "question" and item["dialogue"][0]["question"].startswith("Which")
    detail = client.get(project_path(project) + "/attempts/" + first).json()
    assert detail["status"] == "question" and detail["plan_id"] == plan["id"]
    assert "plan_dialogue" not in detail
    body = {"attempt_id": first, "answer": "Use comma-separated UTF-8."}
    continued = client.post(path + "/answers", json=body).raise_for_status().json()
    assert client.post(path + "/answers", json=body).json() == continued
    assert client.post(path + "/answers", json={**body, "answer": "Other"}).status_code == 409
    assert continued["items"][0]["status"] == "assigned"
    current = continued["items"][0]["attempt_id"]
    assert current != first
    with client.app.state.sessions() as db:
        attempt = db.get(Attempt, current)
        assert attempt.agent_profile["permissions"] == "read-only"
        attempt.slot = 1
        attempt.generation = "3" * 32
        prompt = instructions(settings, attempt, db.get(Task, item["id"]))
        assert body["answer"] in prompt and "Which file format" in prompt and "depends_on" in prompt
    assert len(client.get(project_path(project) + "/attempts").json()) == 2
    assert "plan_dialogue" not in client.get(project_path(project) + "/tasks").json()[0]


def test_pending_questions_are_scoped_to_operator_and_current_attempt(client, project, repository):
    from agensh_factory.models import Control, Task, WorkPlan

    endpoint = "/api/pending-plan-questions"
    peer = member(client)
    path = project_path(project)
    other = (
        client.post(
            "/api/projects",
            json={"name": "Other", "repository": str(repository), "checks": [["python3", "-V"]]},
        )
        .raise_for_status()
        .json()
    )
    other_run, _, other_plan = start_plan(client, other)
    conclude(client, other_plan, '{"question":"Other private question?"}')
    run, detail, plan = start_plan(client, project)
    attempt = plan["items"][0]["attempt_id"]
    conclude(client, plan, '{"question":"First private question?"}')
    grant = path + "/members/alice"
    for role in ("viewer", "operator", "owner"):
        client.put(grant, json={"role": role}).raise_for_status()
        result = peer.get(endpoint).raise_for_status().json()
        assert result["username"] == "alice"
        assert [q["attempt_id"] for q in result["questions"]] == ([] if role == "viewer" else [attempt])
    result = client.get(endpoint)
    assert result.headers["cache-control"] == "no-store"
    questions = result.json()["questions"]
    assert len(questions) == 2
    for q in questions:
        assert set(q) == {"project_id", "plan_id", "step", "title", "attempt_id", "run_name", "asked_at"}
    assert "private question" not in result.text
    client.delete(grant).raise_for_status()
    assert peer.get(endpoint).json()["questions"] == []

    with client.app.state.sessions.begin() as db:
        db.get(Run, other_run["id"]).desired_state = "stopped"
        db.get(Control, 1).restore_id = "f" * 32
    assert client.get(endpoint).json()["questions"] == []
    with client.app.state.sessions.begin() as db:
        db.get(Control, 1).restore_id = None
        row = db.get(Run, run["id"])
        row.state = row.desired_state = "paused"
    assert [q["attempt_id"] for q in client.get(endpoint).json()["questions"]] == [attempt]
    continued = client.post(detail + "/answers", json={"attempt_id": attempt, "answer": "UTF-8"}).json()
    assert client.get(endpoint).json()["questions"] == []
    with client.app.state.sessions.begin() as db:
        row = db.get(Run, run["id"])
        row.state = row.desired_state = "running"
        # A stale task status alone cannot turn an old exchange into a notification.
        db.get(Task, plan["items"][0]["id"]).status = "question"
    assert client.get(endpoint).json()["questions"] == []
    with client.app.state.sessions.begin() as db:
        db.get(Task, plan["items"][0]["id"]).status = "assigned"
    conclude(client, continued, '{"question":"Second private question?"}')
    [next_question] = client.get(endpoint).json()["questions"]
    assert next_question["attempt_id"] == continued["items"][0]["attempt_id"] != attempt
    with client.app.state.sessions.begin() as db:
        db.get(WorkPlan, plan["id"]).state = "discarded"
    assert client.get(endpoint).json()["questions"] == []


def test_valid_proposal_creates_no_implementation_until_review(client, project):
    import json

    run, path, plan = start_plan(client, project)
    conclude(client, plan, "```json\n" + json.dumps(proposal()) + "\n```")
    ready = client.get(path).json()
    assert ready["state"] == "review" and len(ready["steps"]) == 3
    assert ready["proposal_id"] == plan["items"][0]["attempt_id"]
    assert ready["items"][0]["status"] == "planned"
    assert len(client.get(project_path(project) + "/tasks").json()) == 1
    assert (
        client.post(
            project_path(project) + "/attempts/" + ready["proposal_id"] + "/accept",
            json={"head_sha": "b" * 40, "reason": "not delivery"},
        ).status_code
        == 409
    )


def proposal():
    return {
        "summary": "README.md documents the input. Independent parsers feed a shared report.",
        "steps": [
            dict(
                title=t,
                description="Implement " + t,
                criteria="Tests cover wrong file format",
                depends_on=deps,
            )
            for t, deps in [("CSV input", []), ("JSON input", []), ("Unified report", [1, 2])]
        ],
    }


def test_strict_untrusted_model_responses():
    import json

    import pytest

    from agensh_factory.plans import parse_reply

    for mutation in (
        dict(depends_on=[2]),
        dict(depends_on=[1]),
        dict(depends_on=[False]),
        dict(criteria=" "),
        dict(commands=["deploy"]),
        dict(role="owner"),
        dict(role="planner"),
        dict(title="JSON input"),
        dict(description="secret=abc"),
    ):
        value = proposal()
        value["steps"][0].update(mutation)
        with pytest.raises(ValueError):
            parse_reply(json.dumps(value), planning=True)
    for text in (
        '{"question":"?","approve":true}',
        "{}",
        '{"steps":',
        "here's a plan!",
        '{"question":" "}',
        '{"question":"one","question":"two"}',
    ):
        with pytest.raises(ValueError):
            parse_reply(text, planning=True)
    assert parse_reply("Done", planning=False) is None


def proposed(client, project, **kwargs):
    import json

    run, path, plan = start_plan(client, project, **kwargs)
    conclude(client, plan, json.dumps(proposal()))
    ready = client.get(path).raise_for_status().json()
    return run, path, {k: ready[k] for k in ("proposal_id", "summary", "steps")}


def test_approval_is_atomic_and_concurrent_replays_do_not_duplicate(client, project):
    from concurrent.futures import ThreadPoolExecutor
    from copy import deepcopy

    run, path, body = proposed(client, project, workers=2)
    admin = project_path(project)
    peer = member(client)
    client.put(admin + "/members/alice", json={"role": "viewer"}).raise_for_status()
    assert peer.get(path).json()["steps"] == []
    assert peer.post(path + "/approve", json=body).status_code == 403
    assert client.post(path + "/approve", json={**body, "proposal_id": "0" * 32}).status_code == 409
    invalid = deepcopy(body)
    invalid["steps"][0]["depends_on"] = [3]
    assert client.post(path + "/approve", json=invalid).status_code == 422
    assert len(client.get(admin + "/tasks").json()) == 1
    body["steps"][2]["criteria"] = "Show a validated summary"
    body["steps"][1]["role"] = "helper"
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: client.post(path + "/approve", json=body), range(2)))
    for result in responses:
        assert result.status_code == 200, result.text
    plan = responses[0].json()
    assert plan == responses[1].json()
    assert plan["state"] == "running" and plan["approved_by"] == "operator"
    _, first, second, third = plan["items"]
    assert [t["status"] for t in (first, second, third)] == ["assigned", "assigned", "backlog"]
    assert third["dependencies"] == [first["id"], second["id"]]
    tasks = {t["id"]: t for t in client.get(admin + "/tasks").json()}
    assert len(tasks) == 4 and tasks[third["id"]]["criteria"] == "Show a validated summary"
    assert dispatch_run(client, project, run, tasks[third["id"]]).status_code == 409
    assert client.put(admin + "/tasks/" + third["id"], json=tasks[third["id"]]).status_code == 409
    attempts = client.get(admin + "/attempts").json()
    assert len(attempts) == 3 and all(a["run_id"] == run["id"] for a in attempts)
    assert next(a for a in attempts if a["task_id"] == second["id"])["agent_role"] == "helper"
    assert client.post(path + "/approve", json={**body, "summary": "Overwrite"}).status_code == 409
    assert client.get(admin + "/progress").json()["total"] == 3
    stats = client.get(admin + "/progress", params={"run_id": run["id"]}).json()
    assert stats["total"] == 3 and stats["accepted"] == 0
    listed = client.get(admin + "/plans", params={"run_id": run["id"]}).json()
    assert len(listed) == 1 and listed[0]["total"] == 3 and listed[0]["done"] == 0


def test_cannot_approve_closed_run_or_form_an_invalid_plan(client, project):
    run, path, body = proposed(client, project)
    with client.app.state.sessions.begin() as db:
        row = db.get(Run, run["id"])
        row.desired_state = "stopped"
    assert client.post(path + "/approve", json=body).status_code == 409
    assert len(client.get(path).json()["items"]) == 1
    assert client.get(path).json()["state"] == "review"
    assert client.get(path).json()["run_state"] == "stopping"
    [summary] = client.get(project_path(project) + "/plans").json()
    assert summary["run_state"] == "stopping"
    assert (
        client.post(path + "/discard", json={"proposal_id": body["proposal_id"]})
        .raise_for_status()
        .json()["state"]
        == "discarded"
    )
    assert client.post(path + "/approve", json=body).status_code == 409


def transition(db, item, accepted=True):
    """Arrange a local review result with a specific acceptance link."""
    from agensh_factory.models import Attempt, Task

    row = db.get(Attempt, item["attempt_id"])
    task = db.get(Task, item["id"])
    row.status = "accepted" if accepted else "review"
    row.head_sha = "b" * 40
    task.status = "done" if accepted else "review"
    task.accepted_attempt_id = row.id if accepted else None
    task.version += 1


def test_scheduler_only_unlocks_proven_dependencies_and_respects_pausing(client, project, settings):
    from agensh_factory.models import Task
    from agensh_factory.plans import advance

    run, path, body = proposed(client, project, workers=2)
    plan = client.post(path + "/approve", json=body).raise_for_status().json()
    _, left, right, dependent = plan["items"]
    with client.app.state.sessions.begin() as db:
        transition(db, left)
        transition(db, right, False)
        advance(db, settings)
        pending = db.get(Task, dependent["id"])
        assert pending.status == "backlog"
        # A pointer to an accepted attempt for a *different* task is not proof.
        wrong = db.get(Task, right["id"])
        wrong.status = "done"
        wrong.accepted_attempt_id = left["attempt_id"]
        advance(db, settings)
        assert pending.status == "backlog"
        transition(db, right)
        db.get(Run, run["id"]).desired_state = "paused"
        advance(db, settings)
        assert pending.status == "backlog"
    with client.app.state.sessions.begin() as db:
        db.get(Run, run["id"]).desired_state = "running"
        advance(db, settings)
    with client.app.state.sessions.begin() as db:
        advance(db, settings)
    [_, _, _, last] = client.get(path).json()["items"]
    assert last["status"] == "assigned" and last["attempt_id"]
    assert len(client.get(project_path(project) + "/attempts").json()) == 4
    with client.app.state.sessions.begin() as db:
        transition(db, last)
        advance(db, settings)
    assert client.get(path).json()["state"] == "completed"


def test_operator_revoked_while_dependency_pending(client, project, settings):
    from agensh_factory.plans import advance

    _, path, body = proposed(client, project)
    grants = project_path(project) + "/members/alice"
    peer = member(client)
    client.put(grants, json={"role": "operator"}).raise_for_status()
    approved = peer.post(path + "/approve", json=body).raise_for_status().json()
    client.delete(grants).raise_for_status()
    with client.app.state.sessions.begin() as db:
        for item in approved["items"][1:3]:
            transition(db, item)
        advance(db, settings)
    blocked = client.get(path).json()
    assert blocked["items"][3]["status"] == "backlog" and blocked["blocked_reason"]
    assert peer.post(path + "/resume", json={}).status_code == 403
    client.post(path + "/resume", json={}).raise_for_status()
    with client.app.state.sessions.begin() as db:
        advance(db, settings)
    resumed = client.get(path).json()
    assert resumed["items"][3]["status"] == "assigned"
    assert resumed["approved_by"] == "alice" and resumed["dispatch_by"] == "operator"


def test_blocked_step_asks_independently_and_the_next_turn_receives_context(client, project, settings):
    from agensh_factory.assignment import instructions
    from agensh_factory.models import Attempt, Task
    from agensh_factory.plans import context

    _, path, body = proposed(client, project, workers=2)
    approved = client.post(path + "/approve", json=body).raise_for_status().json()
    conclude(client, approved, '{"question":"How should invalid rows be handled?"}', 1)
    pending = client.get(path).json()
    assert [i["status"] for i in pending["items"]] == ["planned", "question", "assigned", "backlog"]
    first = pending["items"][1]
    [question] = client.get("/api/pending-plan-questions").raise_for_status().json()["questions"]
    assert question["plan_id"] == pending["id"]
    assert (question["attempt_id"], question["step"], question["title"]) == (
        first["attempt_id"],
        1,
        "CSV input",
    )
    reply = {"attempt_id": first["attempt_id"], "answer": "Reject them before import."}
    resumed = client.post(path + "/answers", json=reply).raise_for_status().json()
    assert client.get("/api/pending-plan-questions").json()["questions"] == []
    assert resumed["items"][1]["status"] == "assigned"
    assert resumed["items"][2]["attempt_id"] == pending["items"][2]["attempt_id"]
    with client.app.state.sessions() as db:
        task = db.get(Task, first["id"])
        attempt = db.get(Attempt, resumed["items"][1]["attempt_id"])
        attempt.slot = 1
        attempt.generation = "4" * 32
        prompt = instructions(settings, attempt, task, brief=context(db, task))
        assert "Reject them" in prompt and "Make importing transactions reliable" in prompt
        assert "Implement only this approved step" in prompt


def test_usage_bounds_every_turn_to_this_plan_and_distinguishes_missing_cache(client, project):
    from agensh_factory.models import Usage

    run, path, plan = start_plan(client, project)
    assert plan["usage"] == dict(attempts=1, tokens=None, cached=None, partial=False, partial_cache=False)
    first = plan["items"][0]["attempt_id"]
    conclude(client, plan, '{"question":"Which regions?"}')
    assert client.get(path).json()["usage"]["partial"]
    answered = client.post(path + "/answers", json={"attempt_id": first, "answer": "Europe"}).json()
    second = answered["items"][0]["attempt_id"]
    other = client.post(
        project_path(project) + "/plans", json={**request(run), "idempotency_key": "other-goal"}
    ).json()

    def record(key, attempt, n, **kwargs):
        with client.app.state.sessions.begin() as db:
            db.add(
                Usage(
                    project_id=project["id"],
                    run_id=run["id"],
                    attempt_id=attempt,
                    source_key=key,
                    agent="planner",
                    input_tokens=n,
                    output_tokens=2,
                    **kwargs,
                )
            )

    record("x", other["items"][0]["attempt_id"], 1000)
    record("y", None, 1000)
    record("first", first, 100)
    assert client.get(path).json()["usage"] == dict(
        attempts=2, tokens=102, cached=None, partial=False, partial_cache=False
    )
    record("second", second, 75, cached_tokens=32)
    record("third", second, 80, raw_usage={"cached_input_tokens": 0})
    assert client.get(path).json()["usage"] == dict(
        attempts=2, tokens=261, cached=32, partial=False, partial_cache=True
    )
    record("partial", second, None)
    partial = client.get(path).json()["usage"]
    assert partial["tokens"] == 261 and partial["partial"]


def test_planner_can_see_the_actual_workflow_and_avoid_duplicate_tester_tasks(client, project, settings):
    from agensh_factory.assignment import instructions
    from agensh_factory.models import Attempt, Task
    from agensh_factory.plans import context

    for workflow in ("parallel", "integrated", "verified", "manual", "adaptive"):
        run = open_run(client, project, workflow=workflow, workers=2)
        payload = {**request(run), "idempotency_key": "plan-config-" + workflow}
        created = client.post(project_path(project) + "/plans", json=payload).raise_for_status().json()
        item = created["items"][0]
        with client.app.state.sessions() as db:
            attempt = db.get(Attempt, item["attempt_id"])
            task = db.get(Task, item["id"])
            attempt.slot, attempt.generation = 1, "3" * 32
            brief = context(db, task)
            assert brief == {"workflow": workflow, "workers": 2}
            prompt = instructions(settings, attempt, task, brief=brief)
            assert workflow in prompt and "2 worker" in prompt
            assert ("automatic independent Tester" in prompt) is (
                workflow in ("parallel", "integrated", "verified")
            )
            assert ("integration step for multiple leaves" in prompt) is (workflow == "parallel")
            assert '"role":"tester"' not in prompt and '"depends_on"' in prompt
