import time

import pytest
from conftest import dispatch, task
from test_budget_admission import root, set_limit
from test_runs import create_run, dispatch_run, drain

from agensh_factory.models import Project
from agensh_factory.runner import Runner


def capacity(client, project, run=None):
    response = client.get(root(project) + "/capacity", params={"run_id": run["id"]} if run else {})
    assert response.status_code == 200, response.text
    return response.json()


def test_queue_counts_isolation_and_reasons(client, project, settings):
    from test_auth import member
    from test_scheduler import create_other

    other = create_other(client, project)
    run = create_run(client, project)
    queued = dispatch_run(client, project, run, task(client, project)).json()
    extra = dispatch(client, project, task(client, project)).json()
    private = dispatch(client, other, task(client, other)).json()
    assert capacity(client, project)["online"] is False
    runner = Runner(settings)
    try:
        client.put("/api/system", json={"paused": True, "token_limit": 0})
        runner.tick()
        scope = capacity(client, project, run)
        assert scope["online"] and scope["counts"]["queued"] == 1
        assert scope["waiting"] == [dict(id=queued["id"], reason="factory_paused")]
        client.put("/api/system", json={"paused": False, "token_limit": 0})
        project_view = capacity(client, project)
        assert {q["id"]: q["reason"] for q in project_view["waiting"]} == {
            queued["id"]: "run_inactive",
            extra["id"]: "next_turn",
        }
        assert project_view["counts"]["queued"] == 2 and project_view["slots"] == []
        assert private["id"] not in str(project_view)
        assert client.get(root(other) + "/capacity?run_id=" + run["id"]).status_code == 409
        user = member(client)
        assert user.get(root(project) + "/capacity").status_code == 403
        client.put(root(project) + "/members/alice", json={"role": "viewer"})
        assert capacity(user, project)["counts"]["queued"] == 2
        assert user.get(root(other) + "/capacity").status_code == 403
    finally:
        runner.pool.shutdown()
        runner.engine.dispose()


@pytest.mark.parametrize("available", [False, True])
def test_real_child_sample_unavailable_stale_and_release(client, project, settings, monkeypatch, available):
    from agensh_factory import capacity as observer
    from agensh_factory.models import WorkerSnapshot

    if not available:
        monkeypatch.setattr(observer, "sample_groups", lambda pgids: {})
    ready = settings.data / "check.ready"
    release = settings.data / "check.release"
    runner = Runner(settings)
    try:
        with runner.sessions.begin() as db:
            db.get(Project, project["id"]).checks = [
                [
                    "python3",
                    "-c",
                    f"from pathlib import Path;import time;Path({str(ready)!r}).touch()\nwhile not Path({str(release)!r}).exists():time.sleep(.05)",
                ]
            ]
        assert set_limit(client, project, max_workers=1).status_code == 200
        first = dispatch(client, project, task(client, project)).json()
        second = dispatch(client, project, task(client, project)).json()
        runner.tick()
        until = time.monotonic() + 3
        while time.monotonic() < until and not ready.exists():
            time.sleep(0.03)
        assert ready.exists()
        runner.tick()
        report = capacity(client, project)
        assert report["host_limit"] == 2 and report["project_limit"] == 1
        assert report["waiting"] == [dict(id=second["id"], reason="project_capacity")]
        assert report["counts"] == dict(queued=1, running=1, unknown=0, generations=1, attempts=2)
        slot = report["slots"][0]
        assert (
            slot["id"] == first["id"]
            and slot["number"] == 1
            and slot["generation"]
            and slot["health"] == "active"
        )
        if available:
            assert slot["resources"]["rss_bytes"] > 0 and slot["resources"]["source"] == "ps"
            assert slot["resources"]["cpu_percent"] >= 0 and slot["resources"]["processes"] >= 1
        else:
            assert slot["resources"] is None
        assert "pid" not in str(report) and str(ready) not in str(report)
        with runner.sessions.begin() as db:
            state = db.get(WorkerSnapshot, 1)
            state.samples = {first["id"]: {"generation": "wrong", "metrics": {"source": "bad"}}}
        assert capacity(client, project)["slots"][0]["resources"] is None
        with runner.sessions.begin() as db:
            state = db.get(WorkerSnapshot, 1)
            state.samples = {first["id"]: {"generation": slot["generation"], "metrics": {"source": "bad"}}}
            state.observed_at -= 90
        assert capacity(client, project)["slots"][0]["resources"] is None
        release.touch()
        drain(runner)
        assert capacity(client, project)["slots"] == []
    finally:
        release.touch()
        runner.pool.shutdown()
        runner.engine.dispose()


def test_counts_distinct_observed_codex_sessions_and_stale_runtime(client, project, settings):
    from test_scheduler import create_other

    from agensh_factory.models import Attempt, Control, SessionTrace, identifier

    other = create_other(client, project)
    run = create_run(client, project, runtime="codex")
    first, reconnect, missed, waiting = [
        dispatch_run(client, project, run, task(client, project)).json() for _ in range(4)
    ]
    outside = dispatch_run(
        client, project, create_run(client, project, runtime="agensh"), task(client, project)
    ).json()
    hidden = dispatch_run(
        client, other, create_run(client, other, runtime="codex"), task(client, other)
    ).json()
    baseline = dispatch(client, project, task(client, project)).json()
    sessions = client.app.state.sessions
    with sessions.begin() as db:
        now = time.time()
        db.get(Control, 1).runner_heartbeat = now
        for item, native in (
            (first, "a"),
            (reconnect, "a"),
            (missed, None),
            (outside, "A"),  # Opaque identities are case-sensitive even on MySQL.
            (hidden, "c"),
            (baseline, None),
        ):
            row = db.get(Attempt, item["id"])
            row.status = "running" if item is reconnect else "failed"
            row.received_at = row.heartbeat_at = now
            row.generation = native if item is first or item is outside else identifier()
            row.native_session = native
            if native:
                db.add(
                    SessionTrace(
                        attempt_id=row.id,
                        generation=row.generation,
                        last_seq=2,
                        closed_at=None if item is reconnect else now,
                    )
                )
    overview = capacity(client, project)
    assert overview["sessions"] == dict(observed=2, open=1, missing_identity=1)
    assert overview["counts"]["generations"] == 5
    scoped = capacity(client, project, run)
    assert scoped["sessions"] == dict(observed=1, open=1, missing_identity=1)
    assert scoped["counts"]["generations"] == 3
    assert scoped["waiting"][0]["id"] == waiting["id"]
    with sessions.begin() as db:
        # 0.2 generations predate the durable receiver timestamp.
        db.get(Attempt, missed["id"]).received_at = None
        db.get(Attempt, reconnect["id"]).telemetry_error = "Interrupted telemetry"
    detail = client.get(root(project) + "/attempts/" + reconnect["id"] + "/session").json()
    assert detail["state"] == "unknown"
    historical = capacity(client, project, run)
    assert historical["sessions"] == dict(observed=1, open=None, missing_identity=1)
    with sessions.begin() as db:
        db.get(Attempt, reconnect["id"]).telemetry_error = None
        db.get(Attempt, reconnect["id"]).heartbeat_at -= 60
    assert capacity(client, project, run)["sessions"]["open"] is None
    with sessions.begin() as db:
        row = db.get(Attempt, reconnect["id"])
        row.heartbeat_at = time.time()
        db.get(SessionTrace, row.id).closed_at = time.time()
    # Checks are still running after the CLI closes. The slot is not a native thread.
    after = capacity(client, project, run)
    assert after["counts"]["running"] == 1 and after["sessions"]["open"] == 0
    with sessions.begin() as db:
        db.get(Control, 1).runner_heartbeat -= 90
    final = capacity(client, project, run)["sessions"]
    assert final["open"] is None and final["observed"] == 1


def test_worker_renewing_during_capacity_read_is_still_active(client, project, monkeypatch):
    """Under READ COMMITTED a heartbeat can advance after the report starts."""
    from agensh_factory import capacity as observer
    from agensh_factory.models import Attempt, Control

    current = dispatch(client, project, task(client, project)).json()
    admission = observer.Admission

    def renew_during_read(db, capacity):
        scheduler = admission(db, capacity)
        item = db.get(Attempt, current["id"])
        item.heartbeat_at = time.time()
        db.flush()
        return scheduler

    with client.app.state.sessions.begin() as db:
        db.get(Control, 1).runner_heartbeat = time.time()
        row = db.get(Attempt, current["id"])
        row.status, row.generation, row.slot = "running", "active", 1
        db.flush()
        monkeypatch.setattr(observer, "Admission", renew_during_read)
        result = observer.report(db, project["id"], None, 2)
        [slot] = result["slots"]
        assert slot["health"] == "active"
        assert slot["heartbeat_at"] <= result["observed_at"]
