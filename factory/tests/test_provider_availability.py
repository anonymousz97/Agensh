"""Admission honors the selected provider and never substitutes accounts at delivery."""

import json
import time

import pytest
from conftest import task
from sqlalchemy import select
from test_runs import create_run, dispatch_run

from agensh_factory import model_registry
from agensh_factory.models import Attempt, Control, Event, Run, WorkerSnapshot
from agensh_factory.runner import Runner
from agensh_factory.scheduler import Admission


def test_explicit_quota_signals_only_and_no_account_information():
    reply = {
        "accountId": "sensitive",
        "rateLimits": {"credits": {"balance": "sensitive"}, "rateLimitReachedType": "rate_limit_reached"},
        "rateLimitsByLimitId": {
            "codex": {"primary": {"usedPercent": 100, "resetsAt": 1911111111}},
            "other": {"spendControlReached": True},
        },
    }
    # An exhausted-looking percentage or an unrelated bucket doesn't imply a ban or a reset.
    assert model_registry.quota_snapshot(reply) == {"allowed": None, "reset_at": None}
    reply["ordinaryUsageAllowed"] = False
    codex = reply["rateLimitsByLimitId"]["codex"]
    codex["secondary"] = {"resetsAt": 1911111119, "usedPercent": 100}
    assert model_registry.quota_snapshot(reply) == {"allowed": False, "reset_at": 1911111119}
    reply["ordinaryUsageAllowed"] = True
    assert model_registry.quota_snapshot(reply) == {"allowed": True, "reset_at": None}
    reply["ordinaryUsageAllowed"] = None
    codex["spendControlReached"] = True
    assert model_registry.quota_snapshot(reply)["allowed"] is False
    del reply["rateLimitsByLimitId"]
    assert model_registry.quota_snapshot(reply) == {"allowed": False, "reset_at": None}
    for invalid in [None, {}, [], {"rateLimits": "sensitive"}, {"ordinaryUsageAllowed": 0}]:
        assert model_registry.quota_snapshot(invalid) == {"allowed": None, "reset_at": None}


@pytest.fixture
def worker(settings):
    runner = Runner(settings)
    yield runner
    runner.pool.shutdown()
    runner.engine.dispose()


def sample(db, *, models=("account-a",), codex=True, allowed=True, reset=None, age=0, checked=True):
    db.get(Control, 1).runner_heartbeat = time.time()
    samples = {
        "codex": codex,
        "version": "1.0",
        "models": [{"id": model, "default": False, "efforts": ["high"]} for model in models],
    }
    if checked:
        samples["quota"] = {"allowed": allowed, "reset_at": reset}
    db.merge(WorkerSnapshot(id=3, samples=samples, observed_at=time.time() - age))
    db.flush()


def queue(worker, client, project, enabled=True):
    run = create_run(client, project, auto_recover=enabled, runtime="codex", model="account-a")
    with worker.sessions.begin() as db:
        r = db.get(Run, run["id"])
        r.state = r.desired_state = "running"
        r.started_at = time.time()
    row = dispatch_run(client, project, run, task(client, project))
    assert row.is_success, row.text
    return row.json()


def test_codex_holds_are_durable_and_do_not_reserve_slots_or_tokens(worker, client, project):
    item = queue(worker, client, project)
    with worker.sessions.begin() as db:
        row = db.get(Attempt, item["id"])
        for probe, reason in [
            (dict(checked=False), "provider_check"),
            (dict(age=120), "harness_unavailable"),
            (dict(codex=False), "harness_unavailable"),
            (dict(models=("another",)), "model_unavailable"),
            (dict(models=()), "model_unavailable"),
            (dict(allowed=False, reset=1), "quota_exhausted"),
        ]:
            sample(db, **probe)
            admission = Admission(db, 2, worker.settings)
            assert admission.reason(row) == reason
            assert admission.next() is None
            assert row.waiting["reason"] == reason
            assert row.status == "queued" and row.slot is None and row.reservation_tokens == 0
    worker.recover()
    with worker.sessions.begin() as db:
        row = db.get(Attempt, item["id"])
        # A lost provider sample, worker restart or a reset time in the past cannot release a known ban.
        for probe in (dict(allowed=None), dict(allowed=None, age=120), dict(allowed=None)):
            sample(db, **probe)
            assert Admission(db, 2, worker.settings).next() is None
        sample(db)
        ready = Admission(db, 2, worker.settings).next()
        assert ready.id == row.id and ready.slot == 1 and not ready.waiting
        assert ready.agent_profile == item["agent_profile"]
        db.flush()
        events = db.scalars(select(Event).where(Event.attempt_id == row.id)).all()
        assert sum(e.kind == "attempt.resumed" for e in events) == 1
        assert sum(e.kind == "attempt.waiting" for e in events) <= 6
        assert "account-a" not in json.dumps([e.detail for e in events if e.kind == "attempt.waiting"])


def test_a_blocked_model_does_not_starve_another_in_same_role(worker, client, project):
    first = queue(worker, client, project)
    with worker.sessions() as db:
        run = db.get(Run, first["run_id"])
    second = dispatch_run(
        client,
        project,
        {"id": run.id, "runtime": "codex"},
        task(client, project, agent={"role": first["agent_role"], "model": "other"}),
    ).json()
    with worker.sessions.begin() as db:
        sample(db, models=("other",))
        admitted = Admission(db, 2, worker.settings).next()
        assert admitted.id == second["id"]
        assert db.get(Attempt, first["id"]).waiting["reason"] == "model_unavailable"


def test_legacy_runs_and_unsupported_quota_do_not_require_a_positive_signal(worker, client, project):
    opt_out = queue(worker, client, project, enabled=False)
    unknown = queue(worker, client, project)
    with worker.sessions.begin() as db:
        sample(db, allowed=False)
        assert Admission(db, 2, worker.settings).next().id == opt_out["id"]
        sample(db, allowed=None)
        assert Admission(db, 2, worker.settings).next().id == unknown["id"]


def test_tester_waits_if_model_disappears_while_developer_runs(worker, client, project):
    from test_plans import open_run
    from test_revision import candidate
    from test_verification import verify

    from agensh_factory import verification
    from agensh_factory.models import Project

    run = open_run(client, project, auto_recover=True, workflow="verified", model="account-a", effort="high")
    item = task(client, project)
    dispatch_run(client, project, run, item).raise_for_status()
    with worker.sessions.begin() as db:
        sample(db)
        author = Admission(db, 2).next()
        author.native_session = "author-" + author.id
        candidate(db, worker.settings, author, "tested change", "deployment.txt")
        sample(db, models=("other",))
        verification.publish(worker, db, author, db.get(Project, project["id"]), db.get(Run, run["id"]))
        db.flush()
        assert not author.error
        tester = db.scalars(select(Attempt).where(Attempt.status == "queued")).one()
        assert tester.flow["head_sha"] == author.head_sha
        assert tester.agent_profile["model"] == "account-a"
        assert Admission(db, 2).next() is None
        assert tester.waiting["reason"] == "model_unavailable"
        sample(db, models=())
        assert Admission(db, 2).next() is None
        sample(db)
        snapshot = db.get(WorkerSnapshot, 3)
        snapshot.samples = {**snapshot.samples, "models": [{"id": "account-a", "efforts": ["low"]}]}
        assert Admission(db, 2).next() is None
        sample(db)
        assert verify(db, worker).status == "review"


def test_denied_quota_is_not_forgotten_while_all_slots_are_in_use(worker, client, project):
    from agensh_factory import availability

    item = queue(worker, client, project)

    def publish(db, allowed):
        sample(db, allowed=allowed)
        availability.publish(db, 3, db.get(WorkerSnapshot, 3).samples)
        db.flush()

    with worker.sessions.begin() as db:
        publish(db, False)
        # No Admission was possible before the worker disappeared.
        assert db.get(Attempt, item["id"]).waiting is None
    worker.recover()
    with worker.sessions.begin() as db:
        publish(db, None)
        assert Admission(db, 1).next() is None
        row = db.get(Attempt, item["id"])
        assert row.waiting["reason"] == "quota_exhausted"
        publish(db, True)
        assert Admission(db, 1).next().id == row.id


def test_antigravity_requires_recovery_for_each_previously_denied_window(worker, client, project):
    from agensh_factory import availability

    item = queue(worker, client, project)
    with worker.sessions.begin() as db:
        sample(db)
        row = db.get(Attempt, item["id"])
        run = db.get(Run, row.run_id)
        run.runtime = run.harness = row.runtime = "antigravity"
        run.model = "gemini-pro"
        run.mgy_profile = "work"
        row.agent_profile = {**row.agent_profile, "model": run.model, "mgy_profile": "work"}
        db.flush()

        def publish(**windows):
            profile = {
                "name": run.mgy_profile,
                "models": [{"id": run.model}],
                "quotas": [
                    {"group": "Gemini Models", "window": window, "remaining": n}
                    for window, n in windows.items()
                ],
            }
            availability.publish(db, 4, {"profiles": [profile]})
            db.flush()

        for windows in (dict(day=0, week=0), dict(day=50), dict(hour=100, day=60)):
            publish(**windows)
            assert Admission(db, 1).next() is None
            assert row.waiting["reason"] == "quota_exhausted"
        publish(week=100)
        assert Admission(db, 1).next().id == row.id


def test_antigravity_resumes_only_the_original_profile_and_model_group(worker, client, project):
    item = queue(worker, client, project)
    with worker.sessions.begin() as db:
        sample(db, allowed=False)
        row = db.get(Attempt, item["id"])
        run = db.get(Run, row.run_id)
        run.runtime = run.harness = row.runtime = "antigravity"
        run.model = "gemini-pro"
        run.mgy_profile = "work"
        row.agent_profile = {**row.agent_profile, "model": run.model, "mgy_profile": "work"}

        def profiles(remaining, name="work", active=True):
            entries = [
                {"group": "Gemini Models", "remaining": remaining, "reset_at": 2000000000},
                {"group": "Claude and GPT models", "remaining": 0},
            ]
            record = {"name": name, "models": [{"id": run.model}], "quotas": entries if active else []}
            db.merge(WorkerSnapshot(id=4, observed_at=time.time(), samples={"profiles": [record]}))
            db.flush()

        profiles(100, "other")
        assert Admission(db, 1, worker.settings).next() is None
        profiles(0)
        assert Admission(db, 1, worker.settings).next() is None
        assert row.waiting["reason"] == "quota_exhausted" and row.waiting["reset_at"] == 2000000000
        profiles(100, active=False)
        assert Admission(db, 1, worker.settings).next() is None
        profiles(10)
        assert Admission(db, 1, worker.settings).next().id == row.id
        assert row.agent_profile["mgy_profile"] == "work"


def test_start_rechecks_missing_harness_twice_then_fails_visibly(worker, client, project):
    from dataclasses import replace

    from test_runs import action, latest

    worker.settings = replace(worker.settings, codex_binary="/no/such/command")
    run = create_run(client, project, runtime="auto", auto_recover=True)
    assert action(client, project, run, "start").is_success
    for number in (1, 2):
        worker.controls()
        pending = latest(client, project, run)
        assert pending["state"] == "starting"
        marker = pending["checkpoint"]
        assert marker["phase"] == "provider_retry" and marker["round"] == number
        assert marker["retry_at"] > time.time()
        worker.controls()
        assert latest(client, project, run)["checkpoint"] == marker
        with worker.sessions.begin() as db:
            row = db.get(Run, run["id"])
            assert row.prepare_token is None
            row.prepare_until = time.time() - 1
    worker.controls()
    assert latest(client, project, run)["state"] == "failed"


def test_deferred_start_honors_stop_and_bad_checks_fail_immediately(worker, client, project):
    from dataclasses import replace

    from test_runs import action, latest

    worker.settings = replace(worker.settings, codex_binary="/no/such/command")
    run = create_run(client, project, runtime="codex", auto_recover=True)
    assert action(client, project, run, "start").is_success
    worker.tick()
    current = latest(client, project, run)
    assert current["state"] == "starting" and current["checkpoint"]["phase"] == "provider_retry"
    assert action(client, project, current, "stop").is_success
    worker.tick()
    assert latest(client, project, run)["state"] == "stopped"
    run = create_run(client, project, runtime="codex", auto_recover=True)
    with worker.sessions.begin() as db:
        db.get(Run, run["id"]).checks = [["definitely-not-an-installed-command"]]
    assert action(client, project, run, "start").is_success
    worker.tick()
    assert latest(client, project, run)["state"] == "failed"


def test_explicit_sandbox_denial_stops_without_provider_retry(worker, client, project, monkeypatch):
    from test_runs import action, latest

    from agensh_factory import preflight

    def denied(*args):
        raise preflight.SandboxBlocked("Codex sandbox mount denied")

    monkeypatch.setattr(preflight, "harness", denied)
    run = create_run(client, project, runtime="agensh", auto_recover=True)
    assert action(client, project, run, "start").is_success
    worker.controls()
    rejected = latest(client, project, run)
    assert rejected["state"] == "failed"
    assert rejected["reason"] == "Codex sandbox mount denied"
    assert rejected["checkpoint"]["phase"] == "failed"
    assert "retry_at" not in rejected["checkpoint"]
    with worker.sessions() as db:
        assert db.scalar(select(Attempt)) is None
