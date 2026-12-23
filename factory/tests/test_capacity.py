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
