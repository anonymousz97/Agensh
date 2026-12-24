"""Test real persistence, routing, and per-assignment snapshots through the HTTP API."""

from conftest import dispatch, task
from test_runs import create_run, dispatch_run


def configure(client, project=None, version=0, **config):
    prefix = f"/api/projects/{project['id']}" if project else "/api"
    return client.put(f"{prefix}/agents", json={"version": version, **config})


def test_policy_scope_validation_and_stale_edit(client, project, repository):
    path = f"/api/projects/{project['id']}/agents"
    assert client.get(path).json()["project"]["version"] == 0
    global_profiles = {"main": {"model": "primary", "effort": "high"}, "helper": {"model": "small"}}
    assert configure(client, profiles=global_profiles).status_code == 200
    profiles = {"helper": {"effort": "low", "runtime": "codex", "token_limit": 8000}}
    assert configure(client, project, profiles=profiles).status_code == 200
    assert configure(client, project, profiles={}).status_code == 409
    result = client.get(path).json()
    assert result["global"]["profiles"] == global_profiles
    assert result["project"]["profiles"] == profiles
    assert result["project"]["version"] == 1
    other = client.post("/api/projects", json={"name": "other", "repository": str(repository)}).json()
    other_policy = client.get(f"/api/projects/{other['id']}/agents").json()
    assert other_policy["project"]["profiles"] == {}
    assert other_policy["global"] == result["global"]
    for invalid in (
        {"missing": {}},
        {"main": {"model": "--help"}},
        {"helper": {"token_limit": -1}},
        {"main": {"permissions": "unrestricted"}},
        {"main": {"provider": "custom"}},
        {"main": {"effort": 'high"'}},
        {"helper": {"skills": ["../secret"]}},
        {"main": {"timeout": 0}},
        {"planner": {"model": "one", "fallback_model": "one"}},
    ):
        assert configure(client, project, 1, profiles=invalid).status_code == 422
    assert configure(client, project, 1, rules=[{"role": "helper"}]).status_code == 422
    assert client.get(path).json()["project"]["version"] == 1
    assert configure(client, project, 1).json()["profiles"] == {}
    events = client.get(f"/api/projects/{project['id']}/events").json()
    assert sum(e["kind"] == "agents.updated" for e in events) == 2


def test_assignment_precedence_routing_and_replay(client, project):
    assert configure(
        client,
        profiles={"default": {"timeout": 90}, "helper": {"model": "small", "effort": "low"}},
        rules=[{"kind": "review", "role": "reviewer"}],
    ).is_success
    assert configure(
        client,
        project,
        profiles={"helper": {"runtime": "codex", "model": "local"}, "main": {"model": "big"}},
        rules=[{"kind": "review", "complexity": "simple", "role": "helper"}],
    ).is_success
    run = create_run(client, project, runtime="auto", timeout=120)
    primary = task(client, project)
    helper = task(client, project, agent={"kind": "review", "complexity": "simple"})
    secondary = dispatch_run(client, project, run, helper).json()
    assert secondary["runtime"] == "codex"
    assert secondary["agent_role"] == "helper"
    spec = secondary["agent_profile"]
    assert spec["model"] == "local" and spec["model_source"] == "project.helper"
    assert spec["effort"] == "low" and spec["timeout"] == 90
    assert spec["role_source"] == "project.rules" and spec["versions"] == {"global": 1, "project": 1}
    main = dispatch_run(client, project, run, primary).json()
    assert main["runtime"] == "agensh" and main["agent_role"] == "main"
    assert main["agent_profile"]["model"] == "big"
    pinned = create_run(client, project, runtime="agensh", model="run-model", effort="medium")
    item = task(client, project, agent={"role": "helper", "kind": "review"})
    override = dispatch_run(client, project, pinned, item).json()
    assert (
        override["agent_profile"]["model_source"] == "run" and override["agent_profile"]["effort"] == "medium"
    )
    assert override["runtime"] == "agensh" and override["agent_role"] == "helper"
    item = task(client, project, agent={"kind": "review", "model": "special", "effort": "high"})
    override = dispatch_run(client, project, pinned, item).json()
    assert override["agent_profile"]["model_source"] == "task" and override["agent_role"] == "reviewer"
    assert override["agent_profile"]["effort"] == "high"
    assert configure(client, project, 1).is_success
    assert dispatch_run(client, project, run, helper).json() == secondary
    assert dispatch_run(client, project, {**run, "runtime": "codex"}, helper).status_code == 409
    check = dispatch(client, project, task(client, project, agent={"role": "main"})).json()
    assert check["agent_profile"] is None and check["agent_role"] is None


def test_policy_permissions_and_private_instructions(client, project):
    from test_auth import member

    peer = member(client)
    path = f"/api/projects/{project['id']}"
    profiles = {"main": {"instructions": "Policy private details", "model": "big"}}
    assert configure(client, profiles=profiles).is_success
    assert configure(client, project, profiles=profiles).is_success
    assert peer.get(path + "/agents").status_code == 403
    for role in ("viewer", "operator", "owner"):
        assert client.put(path + "/members/alice", json={"role": role}).is_success
        response = peer.get(path + "/agents")
        assert response.is_success and not response.json()["admin"]
        assert "private details" not in str(response.json()["global"])
        assert ("private details" in str(response.json()["project"])) == (role == "owner")
        assert configure(peer, version=1).status_code == 403
        if role != "owner":
            assert configure(peer, project, 1).status_code == 403
    assert configure(peer, project, 1, disabled_models=["big"]).status_code == 422
    assert configure(peer, project, 1, profiles=profiles).is_success
    run = create_run(client, project, runtime="agensh")
    response = dispatch_run(client, project, run, task(client, project))
    assert response.is_success and "private details" not in response.text
    for endpoint in ("/attempts", "/attempts/page", "/events"):
        assert "private details" not in peer.get(path + endpoint).text


def catalog(client, *, age=0):
    import time

    from agensh_factory.models import Control, WorkerSnapshot
    from agensh_factory.pricing import publish

    with client.app.state.sessions.begin() as db:
        db.get(Control, 1).runner_heartbeat = time.time()
        db.merge(
            WorkerSnapshot(
                id=3,
                observed_at=time.time() - age,
                samples={
                    "codex": True,
                    "version": "codex-cli 0.180.0",
                    "models": [
                        {
                            "id": "one",
                            "name": "One",
                            "default": True,
                            "efforts": ["low", "high"],
                            "default_effort": "high",
                        },
                        {
                            "id": "two",
                            "name": "Two",
                            "default": False,
                            "efforts": ["low"],
                            "default_effort": "low",
                        },
                    ],
                },
            )
        )
        if not age:
            publish(
                db,
                provider="codex",
                model="one",
                version="current",
                effective_at=1,
                currency="USD",
                input_rate="2.3",
                read_rate="1",
                write_rate="3",
                output_rate="12",
            )


def test_worker_registry_preview_and_fallback(client, project):
    path = f"/api/projects/{project['id']}"
    assert client.get(path + "/agents").json()["registry"]["status"] == "offline"
    catalog(client)
    registry = client.get(path + "/agents").json()["registry"]
    assert registry["status"] == "ready" and registry["provider"] == "codex"
    primary, small = registry["models"]
    assert primary["price"]["input"] == "2.3" and primary["price"]["currency"] == "USD"
    assert small["price"] is None
    run = create_run(client, project, runtime="auto")
    item = task(client, project)
    profiles = {
        "main": {"model": "retired", "fallback_model": "two", "effort": "low", "instructions": "private"}
    }
    assert configure(client, profiles=profiles).is_success
    query = path + f"/tasks/{item['id']}/agent?run_id={run['id']}"
    preview = client.get(query)
    assert "private" not in preview.text
    spec = preview.json()["agent_profile"]
    assert spec["model"] == "two" and spec["requested_model"] == "retired"
    assert spec["fallback_reason"] == "not_listed"
    assert dispatch_run(client, project, run, item).json()["agent_profile"] == spec
    other = task(client, project, agent={"effort": "high"})
    assert dispatch_run(client, project, run, other).status_code == 409
    profiles["main"]["model"] = "one"
    assert configure(client, version=1, profiles=profiles, disabled_models=["one"]).is_success
    chosen = dispatch_run(client, project, run, task(client, project)).json()["agent_profile"]
    assert chosen["model"] == "two" and chosen["fallback_reason"] == "disabled"
    assert configure(client, version=2, profiles=profiles, disabled_models=["one", "two"]).is_success
    assert dispatch_run(client, project, run, task(client, project)).status_code == 409
    catalog(client, age=200)
    assert client.get(path + "/agents").json()["registry"]["status"] == "stale"
    assert configure(client, version=3, profiles=profiles, disabled_models=["one"]).is_success
    assert dispatch_run(client, project, run, task(client, project)).status_code == 409
    assert configure(client, version=4, profiles=profiles).is_success
    assert dispatch_run(client, project, run, task(client, project)).json()["agent_profile"]["model"] == "one"


def test_task_page_previews_are_scoped_and_cannot_be_silently_replaced(client, project, repository):
    path = f"/api/projects/{project['id']}"
    catalog(client)
    run = create_run(client, project, runtime="auto")
    invalid = task(client, project, agent={"effort": "high"})
    valid = task(client, project, agent={"role": "helper"})
    assert configure(
        client,
        project,
        profiles={"helper": {"model": "one", "instructions": "hidden"}, "main": {"model": "two"}},
    ).is_success
    url = path + "/tasks/page?with_agent=true&agent_run_id="
    result = client.get(url + run["id"])
    assert "hidden" not in result.text
    rows = {item["id"]: item["assignment"] for item in result.json()["items"]}
    assert "effort" in rows[invalid["id"]]["error"]
    preview = rows[valid["id"]]
    assert preview["agent_profile"]["model"] == "one"
    assert configure(client, project, 1, profiles={"helper": {"model": "two"}}).is_success
    command = {
        "version": 1,
        "runtime": "auto",
        "run_id": run["id"],
        "idempotency_key": "compare-preview",
        "agent_revision": preview["agent_profile"]["revision"],
    }
    assert client.post(path + f"/tasks/{valid['id']}/dispatch", json=command).status_code == 409
    assert not client.get(path + "/attempts").json()
    other = client.post(
        "/api/projects", json={"name": "Second", "repository": str(repository), "checks": [["true"]]}
    ).json()
    foreign = create_run(client, other, runtime="codex")
    assert client.get(url + foreign["id"]).status_code == 409


def test_legacy_task_editor_keeps_existing_role_until_explicitly_cleared(client, project):
    item = task(client, project, agent={"role": "planner", "effort": "low"})
    url = f"/api/projects/{project['id']}/tasks/{item['id']}"
    data = dict(version=1, title="Revised plan", criteria="pass")
    updated = client.put(url, json=data).raise_for_status().json()
    assert updated["agent"] == item["agent"]
    data.update(version=2, agent=None)
    assert client.put(url, json=data).raise_for_status().json()["agent"] is None


def test_concurrent_policy_writes_do_not_lose_a_revision(client, project):
    from concurrent.futures import ThreadPoolExecutor

    for target in (None, project):

        def save_role(role, target=target):
            return configure(client, target, profiles={role: {"effort": "low"}}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save_role, ["helper", "main"]))
        assert sorted(results) == [200, 409]
        info = client.get(f"/api/projects/{project['id']}/agents").json()["project" if target else "global"]
        assert info["version"] == 1 and len(info["profiles"]) == 1


def test_invalid_effort_is_rejected_before_saving_a_known_model_pair(client, project):
    catalog(client)
    invalid = {"model": "two", "effort": "high"}
    result = configure(client, project, profiles={"main": invalid})
    assert result.status_code == 409 and "effort" in result.text
    create = client.post(f"/api/projects/{project['id']}/runs", json={"name": "blocked", **invalid})
    assert create.status_code == 409 and "effort" in create.text
    draft = client.post(
        f"/api/projects/{project['id']}/tasks", json={"title": "draft", "criteria": "pass", "agent": invalid}
    )
    assert draft.status_code == 409 and "effort" in draft.text
    assert configure(client, project, profiles={"main": {"model": "two", "effort": "low"}}).is_success


def test_retry_reresolves_profiles_but_replaying_the_same_command_does_not(client, project):
    from agensh_factory.models import Attempt, Run, Task

    run = create_run(client, project, runtime="auto")
    item = task(client, project, agent={"role": "helper"})
    first = dispatch_run(client, project, run, item).raise_for_status().json()
    assert first["runtime"] == "agensh"
    with client.app.state.sessions.begin() as db:
        active = db.get(Run, run["id"])
        active.state = active.desired_state = "running"
        db.get(Attempt, first["id"]).status = "failed"
        old = db.get(Task, item["id"])
        old.status, old.version = "failed", 3
    assert configure(
        client, project, profiles={"helper": {"runtime": "codex", "model": "current"}}
    ).is_success
    path = f"/api/projects/{project['id']}/attempts/{first['id']}/retry"
    body = {"version": 3, "idempotency_key": "retry-profile-task"}
    new = client.post(path, json=body).raise_for_status().json()
    assert new["runtime"] == "codex" and new["agent_profile"]["model"] == "current"
    assert new["id"] != first["id"]
    assert configure(client, project, 1).is_success
    assert client.post(path, json=body).raise_for_status().json() == new


def test_agent_policies_and_assignment_survive_offline_restore(settings, client, project, tmp_path):
    from test_restore import new_sqlite

    from agensh_factory.agents import policy
    from agensh_factory.backup import backup
    from agensh_factory.db import connect
    from agensh_factory.models import Attempt, Task
    from agensh_factory.restore import restore

    assert configure(client, profiles={"helper": {"model": "short"}}).is_success
    assert configure(client, project, profiles={"helper": {"effort": "low"}}).is_success
    item = task(client, project, agent={"role": "helper"})
    run = create_run(client, project, runtime="auto")
    first = dispatch_run(client, project, run, item).raise_for_status().json()
    assert configure(client, project, 1, profiles={"helper": {"model": "new"}}).is_success
    archive = tmp_path / "agents-archive"
    backup(settings, client.app.state.sessions, archive)
    target = new_sqlite(settings, tmp_path / "copy")
    engine, sessions = connect(target.database_url)
    try:
        restore(target, sessions, archive)
        with sessions() as db:
            assert policy(db, "global").version == 1
            assert policy(db, project["id"]).version == 2
            assert policy(db, project["id"]).profiles["helper"]["model"] == "new"
            assert db.get(Task, item["id"]).agent["role"] == "helper"
            attempt = db.get(Attempt, first["id"])
            assert attempt.agent_profile["model"] == "short" and attempt.status == "unknown"
    finally:
        engine.dispose()


def test_worker_default_is_pinned_when_catalog_changes(client, project):
    from agensh_factory.models import WorkerSnapshot

    catalog(client)
    run = create_run(client, project, runtime="auto")
    initial = task(client, project)
    next_item = task(client, project)
    url = f"/api/projects/{project['id']}/tasks/{next_item['id']}"
    preview = client.get(url + "/agent?run_id=" + run["id"]).raise_for_status().json()["agent_profile"]
    assert preview["model_source"] == "worker" and preview["model"] == "one"
    confirmed = dispatch_run(client, project, run, initial).raise_for_status().json()
    assert confirmed["agent_profile"] == preview
    with client.app.state.sessions.begin() as db:
        row = db.get(WorkerSnapshot, 3)
        items = [{**item, "default": item["id"] == "two"} for item in row.samples["models"]]
        row.samples = {**row.samples, "models": items}
    dispatch_data = dict(version=1, runtime="auto", run_id=run["id"], idempotency_key="pin-default")
    stale = client.post(url + "/dispatch", json={**dispatch_data, "agent_revision": preview["revision"]})
    assert stale.status_code == 409
    assert dispatch_run(client, project, run, initial).json() == confirmed
    assert client.post(url + "/dispatch", json=dispatch_data).json()["agent_profile"]["model"] == "two"
