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
    assert client.get(project_path(project) + "/attempts/" + first).json()["status"] == "question"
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
