"""Run the real queue, leases and normalized ledger. Never start a billable receiver."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from conftest import dispatch, task
from sqlalchemy import select
from test_agents import configure
from test_budget_admission import root, set_limit, status
from test_routing import pools, preview, publish, ready, save
from test_runs import create_run, dispatch_run

from agensh_factory.budget import interrupt_if_exhausted
from agensh_factory.models import Attempt, QuotaClaim, Run, Usage
from agensh_factory.recovery import recover_attempt
from agensh_factory.runner import Cancelled, Runner
from agensh_factory.scheduler import Admission
from agensh_factory.telemetry import record


@pytest.fixture
def workers(settings, monkeypatch):
    gate = Event()
    runners = [Runner(settings) for _ in range(2)]
    for worker in runners:
        monkeypatch.setattr(worker, "execute", lambda _: gate.wait(timeout=30))
    try:
        yield runners
    finally:
        gate.set()
        for worker in runners:
            worker.pool.shutdown()
            worker.engine.dispose()


def balance(client, project):
    return pools(client, project)[0]["balance"]


def test_shared_pool_atomic_claim_replay_cache_and_lease_recovery(
    client, project, settings, workers, repository
):
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    publish(client)
    first, second = ready(client, project), ready(client, project, "codex")
    pool = save(client, project, first, second)
    assert set_limit(client, project, token_limit=2000, reservation_tokens=400).status_code == 200
    for run in (first, second):
        assert dispatch_run(client, project, run, task(client, project)).is_success
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(lambda worker: worker.tick(controls=False), workers))
    with workers[0].sessions.begin() as db:
        active = db.scalars(select(Attempt).where(Attempt.status == "running")).one()
        pending = db.scalars(select(Attempt).where(Attempt.status == "queued")).one()
        assert active.reservation_tokens == 600
        assert Admission(db, 2).reason(pending) == "pool_budget"
        assert db.get(QuotaClaim, active.id).pool_id == pool["id"]
        used = {
            "usage": {
                "input_tokens": 210,
                "output_tokens": 45,
                "cached_input_tokens": 170,
                "reasoning_tokens": 10,
            }
        }
        assert record(db, project["id"], "once", used, active.id)
        assert not record(db, project["id"], "once", used, active.id)
        db.add(
            Usage(
                project_id=project["id"],
                run_id=active.run_id,
                attempt_id=active.id,
                source_key="final",
                generation=active.generation,
                agent="final-evaluation",
                input_tokens=3000,
                output_tokens=20,
                final_evaluation=True,
            )
        )
        db.add(
            Usage(
                project_id=project["id"],
                run_id=active.run_id,
                attempt_id=active.id,
                source_key="unrelated",
                generation="another",
                agent="agent",
                input_tokens=4,
                output_tokens=12,
                final_evaluation=False,
            )
        )
        for label, project_id, run_id, amount in (
            ("different-project", other["id"], active.run_id, 1200),
            # Still counts against this project's separate 2,000 token budget.
            ("different-run", project["id"], pending.run_id, 120),
            ("incomplete-elsewhere", project["id"], pending.run_id, None),
        ):
            db.add(
                Usage(
                    project_id=project_id,
                    run_id=run_id,
                    attempt_id=active.id,
                    source_key=label,
                    generation=active.generation,
                    agent="agent",
                    input_tokens=amount,
                    output_tokens=20,
                )
            )
        active.lease_until = 0
    report = balance(client, project)
    assert report["used"] == 255 and report["reserved"] == 345 and report["available"] == 400
    assert report["active"] == 1 and report["degraded"] == 0 and report["measured"] == 1
    workers[1].tick(controls=False)
    assert balance(client, project)["reserved"] == 345
    workers[1].recover()
    with workers[1].sessions.begin() as db:
        assert db.get(Attempt, active.id).status == "unknown"
        recover_attempt(db, settings, active.id, "confirmed stopped in test", True)
    assert balance(client, project)["reserved"] == 0
    publish(client)
    workers[1].tick(controls=False)
    with workers[1].sessions() as db:
        assert db.get(Attempt, pending.id).status == "running"
    assert balance(client, project)["reserved"] == 600
    assert status(client, project)["project"]["reserved"] == 600


def test_provider_unknown_stale_lock_and_explicit_denial_block_even_manual_or_not_auto_recover(
    client, project
):
    publish(client)
    codex = ready(client, project, "codex", model="one")
    agy = ready(client, project, "antigravity")
    pool = save(client, project, codex, agy)
    item = task(client, project)
    publish(client, allowed=None, remaining=0)
    declined = preview(client, project, item, pool)
    assert declined["selected"] is None
    assert [c["reason"] for c in declined["candidates"]] == ["quota_unknown", "quota_exhausted"]
    publish(client, allowed=None, quotas=[dict(group="Gemini Models", window="hour", remaining=99)])
    assert preview(client, project, item, pool)["selected"] is None
    publish(client, age=600)
    assert preview(client, project, item, pool)["selected"] is None
    publish(client, quotas=[])
    assert configure(client, disabled_models=["one"]).is_success
    assert preview(client, project, item, pool)["selected"] is None
    assert configure(client, version=1).is_success
    publish(client, allowed=None, quotas=[])
    for run in (codex, agy):
        assert dispatch_run(client, project, run, task(client, project)).is_success
    with client.app.state.sessions.begin() as db:
        assert Admission(db, 2).next() is None
        assert {a.waiting["reason"] for a in db.scalars(select(Attempt))} <= {
            "quota_unknown",
            "quota_exhausted",
        }
    publish(client)
    with client.app.state.sessions.begin() as db:
        assert Admission(db, 2).next().runtime == "codex"


def test_pool_gate_cannot_bypass_budgets_role_capacity_or_pause(client, project):
    publish(client)
    first, second = ready(client, project), ready(client, project, "codex")
    pool = save(client, project, first, second, max_workers=1, token_limit=2000)
    assert set_limit(client, project, token_limit=500, reservation_tokens=250).is_success
    item = task(client, project)
    assert preview(client, project, item, pool)["selected"] is None
    assert set_limit(client, project, version=1, token_limit=2500, reservation_tokens=700).is_success
    assert configure(client, project, profiles={"main": {"max_concurrency": 1}}).is_success
    assigned = dispatch_run(client, project, first, item).json()
    with client.app.state.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row.id == assigned["id"] and row.reservation_tokens == 700
    choices = preview(client, project, task(client, project), pool)["candidates"]
    assert [c["reason"] for c in choices] == ["run_capacity", "role_capacity"]
    helper = task(client, project, agent={"role": "helper"})
    assert preview(client, project, helper, pool)["candidates"][1]["reason"] == "pool_capacity"
    save(client, project, first, second, id=pool["id"], version=1, paused=True, token_limit=2000)
    assert preview(client, project, helper, pool)["selected"] is None
    assert dispatch_run(client, project, second, helper).is_success
    checks = dispatch(client, project, task(client, project)).json()
    with client.app.state.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row.id == checks["id"] and row.reservation_tokens == 0
        assert not db.get(QuotaClaim, row.id)


def test_unknown_metering_keeps_conservative_charge_and_requires_owner_ack(client, project, workers):
    from test_auth import member

    publish(client)
    run = ready(client, project, "codex")
    pool = save(client, project, run, token_limit=1800)
    item = task(client, project)
    attempt = dispatch_run(client, project, run, item).json()
    worker = workers[0]
    worker.tick(controls=False)
    with worker.sessions.begin() as db:
        row = db.get(Attempt, attempt["id"])
        db.get(QuotaClaim, row.id).launched_at = time.time()
        record(db, project["id"], "missing", {"usage": None}, row.id)
        worker.finish(db, row, "failed")
    report = balance(client, project)
    assert report["used"] is None and report["missing"] == 1
    assert report["unconfirmed"] == 600 and report["reserved"] == 0
    assert report["unresolved"] == 1 and report["active"] == 0
    assert preview(client, project, task(client, project), pool)["selected"] is None
    peer = member(client)
    client.put(root(project) + "/members/alice", json={"role": "operator"}).raise_for_status()
    url = root(project) + "/routing/" + pool["id"] + "/acknowledge"
    args = dict(attempt_id=row.id, generation=row.generation, reason="Owner checked the incomplete ledger")
    assert peer.post(url, json=args).status_code == 403
    assert client.post(url, json={**args, "generation": "e" * 32}).status_code == 409
    assert client.post(url, json=args).status_code == 200
    report = balance(client, project)
    assert report["missing"] == 1 and report["unresolved"] == 0
    assert report["used"] is None and report["available"] == 1200
    assert preview(client, project, task(client, project), pool)["selected"] == run["id"]


def test_launch_rechecks_provider_and_metering_stops_on_measured_pool_limit(client, project, workers):
    publish(client)
    run = ready(client, project, "codex")
    save(client, project, run)
    attempt = dispatch_run(client, project, run, task(client, project)).json()
    worker = workers[0]
    worker.tick(controls=False)
    publish(client, allowed=False)
    with worker.sessions.begin() as db:
        row = db.get(Attempt, attempt["id"])
        scope = db.get(Run, run["id"])
        with pytest.raises(Cancelled):
            worker.authorize_agent(db, row, scope)
        assert not db.get(QuotaClaim, row.id).launched_at
        worker.finish(db, row, "cancelled")
    report = balance(client, project)
    assert report["reserved"] == report["unconfirmed"] == 0 and report["available"] == 1000
    publish(client)
    other = dispatch_run(client, project, run, task(client, project)).json()
    worker.tick(controls=False)
    with worker.sessions.begin() as db:
        row = db.get(Attempt, other["id"])
        record(db, project["id"], "excess", {"usage": {"input_tokens": 999, "output_tokens": 16}}, row.id)
        interrupt_if_exhausted(db, row, db.get(Run, run["id"]))
        assert row.cancel_requested
    assert balance(client, project)["overage"] == 15


def test_smart_assignment_recovered_before_handoff_requires_new_fresh_evidence(client, project, settings):
    from test_routing import confirm

    publish(client)
    run = ready(client, project, "codex", auto_recover=True)
    pool = save(client, project, run)
    item = task(client, project)
    choice = preview(client, project, item, pool)
    row = confirm(client, project, item, choice).json()
    with client.app.state.sessions.begin() as db:
        first = Admission(db, 2).next()
        assert first.id == row["id"]
    worker = Runner(settings)
    try:
        worker.recover()
        assert balance(client, project)["reserved"] == 0
        with worker.sessions.begin() as db:
            assert Admission(db, 2).next() is None
            assert db.get(Attempt, first.id).status == "failed"
        publish(client)
        with worker.sessions.begin() as db:
            next_row = Admission(db, 2).next()
            assert next_row.recovery["origin_id"] == row["id"]
            assert next_row.generation != first.generation and next_row.run_id == first.run_id
            assert next_row.agent_profile == first.agent_profile
        assert balance(client, project)["reserved"] == 600
        assert confirm(client, project, item, choice).json()["id"] == row["id"]
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()


def test_proven_launch_failure_releases_reservation(client, project, settings):
    from dataclasses import replace

    from test_runs import drain

    publish(client)
    run = ready(client, project, "codex")
    save(client, project, run)
    row = dispatch_run(client, project, run, task(client, project)).json()
    worker = Runner(replace(settings, codex_binary=str(settings.data / "missing-codex")))
    try:
        worker.tick(controls=False)
        drain(worker)
        with worker.sessions() as db:
            attempt = db.get(Attempt, row["id"])
            assert attempt.status == "failed" and "FileNotFoundError" in attempt.error
        state = balance(client, project)
        assert state["reserved"] == state["missing"] == state["unconfirmed"] == 0
        assert state["available"] == 1000
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()


def test_running_incomplete_metering_blocks_new_work_before_owner_reconciliation(client, project):
    publish(client)
    run = ready(client, project, "codex", workers=2)
    pool = save(client, project, run, token_limit=1800)
    row = dispatch_run(client, project, run, task(client, project)).json()
    with client.app.state.sessions.begin() as db:
        claimed = Admission(db, 2).next()
        assert row["id"] == claimed.id
        db.get(QuotaClaim, claimed.id).launched_at = time.time()
        record(db, project["id"], "first", {"usage": None}, claimed.id)
    state = balance(client, project)
    assert state["active"] == 1 and state["degraded"] == 1
    assert state["available"] == 1200 and state["unresolved"] == 0
    selected = preview(client, project, task(client, project), pool)
    assert not selected["selected"] and selected["candidates"][0]["reason"] == "pool_metering"
    assert (
        client.post(
            root(project) + "/routing/" + pool["id"] + "/acknowledge",
            json=dict(attempt_id=claimed.id, generation=claimed.generation, reason="not yet ended"),
        ).status_code
        == 409
    )


def test_auto_runtime_previews_reserve_the_same_amount_as_the_worker(client, project):
    from test_routing import confirm

    publish(client)
    run = ready(client, project, "auto", workers=2)
    pool = save(client, project, run)
    item = task(client, project)
    choice = preview(client, project, item, pool)
    assert choice["candidates"][0]["reservation_tokens"] == 600
    accepted = confirm(client, project, item, choice)
    assert accepted.status_code == 202
    waiting = preview(client, project, task(client, project), pool)
    assert waiting["selected"] is None and waiting["candidates"][0]["reason"] == "pool_queued"
    with client.app.state.sessions.begin() as db:
        assert Admission(db, 2).next().reservation_tokens == 600


@pytest.mark.parametrize("hold", ["effort", "max_concurrency"])
def test_blocked_profile_cannot_hide_other_eligible_work_on_the_same_model(client, project, hold):
    from agensh_factory import availability
    from agensh_factory.models import WorkerSnapshot

    publish(client)
    run = ready(client, project, "codex", workers=2, model="one")
    save(client, project, run, token_limit=2000)
    if hold == "max_concurrency":
        assert dispatch_run(client, project, run, task(client, project)).is_success
        with client.app.state.sessions.begin() as db:
            assert Admission(db, 2).next()
        assert configure(client, project, profiles={"main": {"max_concurrency": 1}}).is_success
    first = task(client, project, agent={"effort": "high" if hold == "effort" else "low"})
    blocked = dispatch_run(client, project, run, first).json()
    if hold == "max_concurrency":
        assert configure(client, project, version=1, profiles={"main": {"max_concurrency": 2}}).is_success
    second = task(client, project, agent={"effort": "low"})
    next_row = dispatch_run(client, project, run, second).json()
    with client.app.state.sessions.begin() as db:
        if hold == "effort":
            observation = db.get(WorkerSnapshot, availability.CODEX)
            catalog = observation.samples
            entry = dict(catalog["models"][0], efforts=["low"])
            observation.samples = dict(catalog, models=[entry])
        admission = Admission(db, 2)
        assert admission.reason(db.get(Attempt, blocked["id"])) in ("role_capacity", "model_unavailable")
        selected = admission.next()
        assert selected and selected.id == next_row["id"]


def test_shared_antigravity_denial_applies_to_new_runs_but_not_other_profiles(client, project):
    from agensh_factory import availability
    from agensh_factory.models import WorkerSnapshot

    publish(client)
    first = ready(client, project, "antigravity")
    pool = save(client, project, first)
    publish(client, remaining=0)
    publish(client, quotas=[dict(group="Gemini Models", window="daily", remaining=100)])
    second = ready(client, project, "antigravity")
    with client.app.state.sessions.begin() as db:
        data = db.get(WorkerSnapshot, availability.ANTIGRAVITY).samples
        normal = dict(data["profiles"][0], name="other-profile")
        availability.publish(db, availability.ANTIGRAVITY, dict(data, profiles=[*data["profiles"], normal]))
    third = create_run(
        client, project, runtime="antigravity", model="gemini-low", mgy_profile="other-profile"
    )
    with client.app.state.sessions.begin() as db:
        other = db.get(Run, third["id"])
        other.state = other.desired_state = "running"
        other.started_at = time.time()
    updated = save(client, project, first, second, third, id=pool["id"], version=pool["version"])
    item = task(client, project)
    suggestion = preview(client, project, item, updated)
    assert [c["reason"] for c in suggestion["candidates"]] == ["quota_exhausted", "quota_exhausted", None]
    assert suggestion["selected"] == third["id"]
    assert "private-login" not in str(suggestion)
    publish(client, remaining=10)
    assert preview(client, project, item, updated)["selected"] == first["id"]


def test_sqlite_ledger_looks_up_usage_once_per_grant():
    from sqlalchemy import create_engine

    from agensh_factory.models import Base
    from agensh_factory.quota import claims

    # Fresh SQLite hosts have no ANALYZE statistics. Using project/run as
    # lookup keys would rescan every other receipt in the run for each grant.
    engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(engine)
        statement = select(claims("project", ["pool"])).compile(
            engine, compile_kwargs={"literal_binds": True}
        )
        with engine.connect() as connection:
            plan = connection.exec_driver_sql("EXPLAIN QUERY PLAN " + str(statement)).all()
        assert any("ix_usage_attempt_id" in detail for *_, detail in plan), plan
    finally:
        engine.dispose()
