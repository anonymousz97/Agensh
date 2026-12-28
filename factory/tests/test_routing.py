"""A smart route is a confirmed choice between approved runs, never a new credential."""

import time
from concurrent.futures import ThreadPoolExecutor

from conftest import task
from sqlalchemy import select
from test_agents import configure
from test_auth import member
from test_budget_admission import root
from test_runs import create_run, dispatch_run

from agensh_factory import availability, routing
from agensh_factory.domain import control
from agensh_factory.models import Attempt, Event, Run, WorkerSnapshot


def publish(client, *, allowed=True, remaining=70, age=0, quotas=None):
    with client.app.state.sessions.begin() as db:
        control(db).runner_heartbeat = time.time()
        availability.publish(
            db,
            availability.CODEX,
            dict(
                codex=True,
                version="codex-cli 0.180.0",
                quota={"allowed": allowed},
                models=[
                    dict(id=model, name=model, default=model == "one", efforts=efforts, default_effort="low")
                    for model, efforts in (("one", ["low", "high"]), ("two", ["low"]))
                ],
            ),
        )
        windows = [dict(group="Gemini Models", window="weekly", remaining=remaining)]
        availability.publish(
            db,
            availability.ANTIGRAVITY,
            dict(
                version="1.6.4",
                profiles=[
                    dict(
                        name="private-login",
                        models=[dict(id="gemini-low", name="Gemini")],
                        quotas=windows if quotas is None else quotas,
                    )
                ],
            ),
        )
        for provider in (availability.CODEX, availability.ANTIGRAVITY):
            db.get(WorkerSnapshot, provider).observed_at -= age


def ready(client, project, runtime="agensh", **values):
    if runtime == "antigravity":
        values.update(mgy_profile="private-login", model="gemini-low")
    run = create_run(client, project, runtime=runtime, **values)
    with client.app.state.sessions.begin() as db:
        row = db.get(Run, run["id"])
        row.state = row.desired_state = "running"
        row.started_at = time.time()
    return run


def config(*runs, **values):
    return {
        "version": 0,
        "name": "Team",
        "token_limit": 1000,
        "reservation_tokens": 600,
        "max_workers": 2,
        "paused": False,
        "rules": [{"run_id": run["id"]} for run in runs],
        "reason": "Owner approved this allocation",
        **values,
    }


def save(client, project, *runs, **values):
    response = client.put(root(project) + "/routing", json=config(*runs, **values))
    assert response.status_code == 200, response.text
    return response.json()


def pools(client, project):
    return client.get(root(project) + "/routing").raise_for_status().json()["pools"]


def path(project, item):
    return root(project) + "/tasks/" + item["id"] + "/route"


def preview(client, project, item, pool):
    result = client.get(path(project, item), params={"pool_id": pool["id"]})
    assert result.status_code == 200, result.text
    return result.json()


def confirm(client, project, item, choice, **values):
    return client.post(
        path(project, item),
        json={
            "version": item["version"],
            "pool_id": choice["pool_id"],
            "revision": choice["revision"],
            "expected_base_sha": choice["base_sha"],
            "idempotency_key": "smart-attempt-1",
            **values,
        },
    )


def test_owner_policy_version_bounds_and_project_scope(client, project, repository):
    publish(client)
    primary = ready(client, project)
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    url = root(project) + "/routing"
    peer = member(client)
    payload = config(primary)
    assert peer.get(url).status_code == 403
    assert pools(client, project) == []
    for role in ("viewer", "operator"):
        client.put(root(project) + "/members/alice", json={"role": role}).raise_for_status()
        assert peer.get(url).status_code == 200
        assert peer.put(url, json=payload).status_code == 403
    client.put(root(project) + "/members/alice", json={"role": "owner"}).raise_for_status()
    for invalid in (
        {"rules": [*payload["rules"], *payload["rules"]]},
        {"token_limit": 0},
        {"reservation_tokens": 0},
        {"reservation_tokens": 1001},
        {"max_workers": 3},
        {"reason": "  "},
        {"rules": [{"run_id": primary["id"], "mgy_profile": "bad"}]},
        {"rules": [{"run_id": primary["id"], "role": "root"}]},
    ):
        assert peer.put(url, json={**payload, **invalid}).status_code in (409, 422)
    assert client.put(root(other) + "/routing", json=payload).status_code == 409
    created = save(peer, project, primary)
    assert created["version"] == 1
    assert peer.put(url, json=payload).status_code == 409
    assert (
        client.put(root(other) + "/routing", json={**payload, "id": created["id"], "version": 1}).status_code
        == 409
    )
    changed = save(peer, project, primary, id=created["id"], version=1, paused=True)
    assert changed["paused"] and changed["version"] == 2
    assert peer.put(url, json={**payload, "id": created["id"], "version": 1}).status_code == 409
    assert pools(peer, project)[0]["paused"]
    assert pools(client, other) == []
    with client.app.state.sessions() as db:
        events = db.scalars(select(Event).where(Event.kind == "routing.updated")).all()
        assert len(events) == 2 and {e.actor for e in events} == {"alice"}
        assert {e.detail["reason"] for e in events} == {payload["reason"]}


def test_never_mix_acceptance_or_delivery_or_bind_a_busy_run(client, project):
    first = ready(client, project)
    second = ready(client, project, "codex")
    url = root(project) + "/routing"
    for run in (
        create_run(client, project),
        ready(client, project, workflow="verified"),
        ready(client, project, delivery="gitea"),
    ):
        assert client.put(url, json=config(first, run)).status_code == 409
    with client.app.state.sessions.begin() as db:
        db.get(Run, second["id"]).affected_ci = True
    assert client.put(url, json=config(first, second)).status_code == 409
    with client.app.state.sessions.begin() as db:
        db.get(Run, second["id"]).affected_ci = False
        db.get(Run, second["id"]).require_product_acceptance = True
    assert client.put(url, json=config(first, second)).status_code == 409
    with client.app.state.sessions.begin() as db:
        db.get(Run, second["id"]).require_product_acceptance = False
        db.get(Run, second["id"]).checks = [["true"]]
    assert client.put(url, json=config(first, second)).status_code == 409
    with client.app.state.sessions.begin() as db:
        db.get(Run, second["id"]).checks = first["checks"]
        db.get(Run, second["id"]).setup = [["true"]]
    assert client.put(url, json=config(first, second)).status_code == 409
    assert dispatch_run(client, project, first, task(client, project)).is_success
    assert client.put(url, json=config(first)).status_code == 409
    assert not pools(client, project)


def test_role_effort_model_override_limits_and_explicit_confirmation(client, project):
    publish(client)
    first = ready(client, project, "auto", model="one")
    second = ready(client, project, "codex", model="two")
    assert configure(
        client,
        project,
        profiles={"helper": {"permissions": "read-only"}},
        rules=[dict(kind="review", complexity="simple", role="helper")],
    ).is_success
    pool = save(
        client,
        project,
        rules=[
            dict(run_id=first["id"], role="helper", kind="review", complexity="simple"),
            dict(run_id=second["id"]),
        ],
    )
    item = task(client, project, agent={"kind": "review", "complexity": "simple"})
    choice = preview(client, project, item, pool)
    assert choice["role"] == "helper"
    assert choice["selected"] == first["id"]
    assert choice["candidates"][0]["permissions"] == "read-only"
    assert not client.get(root(project) + "/attempts").json()
    assert confirm(client, project, item, choice, expected_base_sha="f" * 40).status_code == 409
    assert confirm(client, project, item, choice, revision="0" * 64).status_code == 409
    direct = task(client, project, agent={"role": "main", "model": "one"})
    declined = preview(client, project, direct, pool)
    assert declined["selected"] is None
    assert [c["reason"] for c in declined["candidates"]] == ["rule_mismatch", "task_override"]
    unsupported = task(client, project, agent={"effort": "high"})
    assert preview(client, project, unsupported, pool)["selected"] is None
    result = confirm(client, project, item, choice)
    assert result.status_code == 202, result.text
    row = result.json()
    assert row["run_id"] == first["id"] and row["agent_profile"]["model"] == "one"
    assert row["routing"]["revision"] == choice["revision"]
    assert row["base_sha"] == choice["base_sha"]
    assert row["agent_role"] == "helper" and row["agent_profile"]["permissions"] == "read-only"
    assert configure(client, project, 1).is_success
    assert confirm(client, project, item, choice).json()["id"] == row["id"]
    assert confirm(client, project, item, choice, revision="f" * 64).status_code == 409
    assert len(client.get(root(project) + "/attempts").json()) == 1
    detail = client.get(root(project) + "/attempts/" + row["id"]).json()
    assert detail["routing"] == row["routing"]


def test_first_route_receipt_matches_replay_and_history_after_json_storage(client, project, monkeypatch):
    publish(client)
    pool = save(client, project, ready(client, project))
    item = task(client, project)
    choice = preview(client, project, item, pool)
    original = routing.choose

    def observed(*args):
        # This timestamp round-trips through MySQL JSON as 1798437684.40931.
        return {**original(*args), "observed_at": 1798437684.4093099}

    monkeypatch.setattr(routing, "choose", observed)
    first = confirm(client, project, item, choice).raise_for_status().json()
    replay = confirm(client, project, item, choice).raise_for_status().json()
    detail = client.get(root(project) + "/attempts/" + first["id"]).raise_for_status().json()
    assert first["id"] == replay["id"] == detail["id"]
    assert first["routing"]["revision"] == choice["revision"]
    assert first["routing"] == replay["routing"] == detail["routing"]


def test_approved_provider_fallback_is_explained_and_never_changes_after_queue(client, project):
    publish(client)
    first = ready(client, project, "agensh", model="one")
    second = ready(client, project, "antigravity")
    pool = save(client, project, first, second)
    item = task(client, project)
    peer = member(client)
    url = root(project) + "/members/alice"
    client.put(url, json={"role": "viewer"}).raise_for_status()
    original = preview(peer, project, item, pool)
    assert original["selected"] == first["id"]
    assert confirm(peer, project, item, original).status_code == 403
    client.put(url, json={"role": "operator"}).raise_for_status()
    publish(client, allowed=False)
    assert confirm(peer, project, item, original).status_code == 409
    assert not client.get(root(project) + "/attempts").json()
    choice = preview(peer, project, item, pool)
    assert choice["selected"] == second["id"]
    assert choice["candidates"][0]["reason"] == "quota_exhausted"
    assert choice["candidates"][1]["model"] == "gemini-low"
    assert "private-login" not in str((choice, pools(peer, project)))
    result = confirm(peer, project, item, choice)
    assert result.status_code == 202 and "private-login" not in result.text
    row = result.json()
    publish(client, remaining=0)
    replay = confirm(peer, project, item, choice).json()
    assert replay["run_id"] == second["id"] and replay["id"] == row["id"]
    with client.app.state.sessions() as db:
        assert db.get(Attempt, row["id"]).agent_profile["mgy_profile"] == "private-login"
    client.delete(url).raise_for_status()
    assert confirm(peer, project, item, choice).status_code == 403


def test_simultaneous_previews_cannot_overbook_an_approved_pool(client, project):
    publish(client)
    first = ready(client, project, "codex", workers=2)
    pool = save(client, project, first)
    items = [task(client, project) for _ in range(2)]
    choices = [preview(client, project, item, pool) for item in items]
    assert all(c["selected"] for c in choices)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(lambda item, choice: confirm(client, project, item, choice), items, choices)
        )
    assert sorted(r.status_code for r in results) == [202, 409]
    assert len(client.get(root(project) + "/attempts").json()) == 1


def test_locked_model_or_unavailable_tester_cannot_bypass_policy(client, project):
    publish(client)
    first = ready(client, project, "auto", workflow="verified")
    second = ready(client, project, "antigravity", workflow="verified")
    pool = save(client, project, first, second)
    assert configure(
        client,
        project,
        profiles={"main": {"model": "one", "fallback_model": "two"}, "tester": {"model": "not-installed"}},
    ).is_success
    item = task(client, project)
    result = preview(client, project, item, pool)
    assert result["selected"] == second["id"]
    assert result["candidates"][0]["reason"] == "tester_unavailable"
    assert configure(
        client,
        project,
        1,
        profiles={"main": {"model": "one", "fallback_model": "two"}, "tester": {"model": "two"}},
    ).is_success
    assert configure(client, disabled_models=["one"]).is_success
    result = preview(client, project, item, pool)
    assert result["selected"] == first["id"]
    assert result["candidates"][0]["fallback_reason"] == "disabled"
    assert result["candidates"][0]["model"] == "two"
    manual = task(client, project, agent={"model": "one"})
    assert preview(client, project, manual, pool)["selected"] is None
    assert configure(client, version=1).is_success
    assert confirm(client, project, item, result).status_code == 409
    confirmed = confirm(client, project, item, preview(client, project, item, pool))
    assert confirmed.status_code == 202 and confirmed.json()["independent_qa"]


def test_github_destination_and_required_checks_cannot_change_on_fallback(client, project):
    from test_github_config import CONFIG

    url = root(project)
    publish(client)
    client.put(url + "/github", json={"config": CONFIG}).raise_for_status()
    first = ready(client, project, delivery="github")
    second = ready(client, project, "codex", delivery="github")
    for change in (
        dict(repo="other/repo"),
        dict(required_checks=[]),
        dict(base_branch="unsafe"),
        dict(draft_pr=False),
    ):
        with client.app.state.sessions.begin() as db:
            db.get(Run, second["id"]).github_config = {**first["github_config"], **change}
        assert client.put(url + "/routing", json=config(first, second)).status_code == 409
    with client.app.state.sessions.begin() as db:
        db.get(Run, second["id"]).github_config = first["github_config"]
    pool = save(client, project, first, second)
    item = task(client, project)
    before = preview(client, project, item, pool)
    assert before["selected"] == first["id"] and before["github_repo"] == CONFIG["repo"]
    client.put(url + "/github", json={"previous": CONFIG, "config": None}).raise_for_status()
    assert confirm(client, project, item, before).status_code == 409
    assert preview(client, project, item, pool)["selected"] is None


def test_cross_pool_scope_and_dependency_hold(client, project, repository):
    publish(client)
    first = ready(client, project)
    pool = save(client, project, first)
    other = client.post(
        "/api/projects", json=dict(name="Other", repository=str(repository), checks=[["true"]])
    ).json()
    other_run = ready(client, other)
    other_pool = save(client, other, other_run)
    prerequisite = task(client, project)
    item = task(client, project, dependencies=[prerequisite["id"]])
    result = preview(client, project, item, pool)
    assert result["selected"] is None
    assert result["candidates"][0]["reason"] == "dependencies"
    payload = preview(client, project, prerequisite, pool)
    assert client.get(path(project, prerequisite), params={"pool_id": other_pool["id"]}).status_code == 409
    assert confirm(client, project, prerequisite, payload, pool_id=other_pool["id"]).status_code == 409
    assert confirm(client, other, prerequisite, payload, pool_id=other_pool["id"]).status_code == 409
    assert not client.get(root(project) + "/attempts").json()


def test_database_upgrade_and_archive_preserve_fenced_quotas(client, project, settings, tmp_path):
    from dataclasses import replace

    import pytest
    from alembic import command
    from alembic.config import Config

    from agensh_factory.backup import backup
    from agensh_factory.db import connect, migrate
    from agensh_factory.models import QuotaPool
    from agensh_factory.quota import balance
    from agensh_factory.restore import restore
    from agensh_factory.scheduler import Admission

    publish(client)
    run = ready(client, project, "codex")
    pool = save(client, project, run)
    item = task(client, project)
    row = confirm(client, project, item, preview(client, project, item, pool)).json()
    with client.app.state.sessions.begin() as db:
        active = Admission(db, 2).next()
        assert active.id == row["id"]
    config = Config()
    config.set_main_option(
        "script_location", str(settings.agensh_root / "factory/src/agensh_factory/migrations")
    )
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    with pytest.raises(RuntimeError, match="Cannot discard quota"):
        command.downgrade(config, "0031")
    migrate(settings.database_url)
    archive = tmp_path / "quota-archive"
    backup(settings, client.app.state.sessions, archive)
    target = tmp_path / "quota-restored"
    target.mkdir()
    fresh = replace(settings, data=target, database_url=f"sqlite:///{target / 'factory.db'}")
    migrate(fresh.database_url)
    engine, sessions = connect(fresh.database_url)
    try:
        restore(fresh, sessions, archive)
        with sessions() as db:
            old = db.get(Attempt, row["id"])
            assert old.routing == row["routing"] and old.status == "unknown"
            assert balance(db, db.get(QuotaPool, pool["id"]))["reserved"] == 600
    finally:
        engine.dispose()


def test_pool_report_batches_runs_and_ledger_without_advertising_unknown_as_ready(client, project):
    from sqlalchemy import event

    publish(client, allowed=None)
    with client.app.state.sessions.begin() as db:
        engine = db.get_bind()
        for i in range(100):
            db.add(
                Run(
                    project_id=project["id"],
                    runtime="codex",
                    name=f"Fixture {i}",
                    model="one",
                    started_at=time.time(),
                    checks=project["checks"],
                    state="running",
                    desired_state="running",
                )
            )
    for i in range(4):
        save(client, project, ready(client, project, model="one"), name=f"Pool {i}")
    queries = []

    def count(conn, cursor, statement, *args):
        if statement.strip().upper().startswith("SELECT"):
            queries.append(statement[:50])

    event.listen(engine, "before_cursor_execute", count)
    try:
        snapshot = client.get(root(project) + "/routing").raise_for_status().json()
        assert len(snapshot["pools"]) == 4 and len(snapshot["runs"]) == 100
        assert all(r["hold"] == "quota_unknown" for r in snapshot["runs"] if r["quota_pool_id"])
        assert len(queries) < 18
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert configure(client, disabled_models=["one"]).is_success
    report = client.get(root(project) + "/routing").json()
    assert all(r["hold"] == "model_disabled" for r in report["runs"] if r["quota_pool_id"])


def test_conflicting_route_keys_retain_a_single_collision_and_one_owner(client, project):
    publish(client)
    run = ready(client, project)
    pool = save(client, project, run)
    item = task(client, project)
    choice = preview(client, project, item, pool)
    keys = ["route-command-1", "route-command-2"]

    def send(key):
        return confirm(client, project, item, choice, idempotency_key=key)

    with ThreadPoolExecutor(max_workers=2) as workers:
        replies = list(workers.map(send, keys))
    assert sorted(reply.status_code for reply in replies) == [202, 409]
    owner = next(reply.json()["id"] for reply in replies if reply.status_code == 202)
    for key, reply in zip(keys, replies, strict=True):
        retry = send(key)
        assert retry.status_code == reply.status_code
        assert retry.json()["id" if retry.status_code == 202 else "attempt_id"] == owner
    conflicts = client.get(root(project) + "/conflicts/claims").json()["items"]
    assert len(conflicts) == 1 and conflicts[0]["attempt_id"] == owner
    assert len(client.get(root(project) + "/attempts").json()) == 1
