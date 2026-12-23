"""Paid opt-in tests of an installed and authenticated Codex harness on disposable Git input."""

import json
import os
import shutil
import time

import pytest
from conftest import task
from test_runs import action, create_run, dispatch_run, latest

from agensh_factory.runner import Runner

pytestmark = pytest.mark.skipif(
    os.environ.get("FACTORY_LIVE_CODEX") != "1",
    reason="opt in to billable real Codex calls with FACTORY_LIVE_CODEX=1",
)


def wait_for(worker, predicate, deadline):
    while time.monotonic() < deadline:
        worker.tick()
        if predicate():
            return
        time.sleep(0.25)
    pytest.fail("Live Codex run exceeded the independent smoke deadline")


@pytest.mark.parametrize("budget,expect", [(1, "cancelled"), (250000, "review")], ids=["stop", "delivery"])
def test_real_codex_lifecycle(client, project, settings, repository, budget, expect):
    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("one live session per case on disposable SQLite")
    assert shutil.which(settings.codex_binary), "Real Codex executable required"
    root = "/api/projects/" + project["id"]

    def view():
        return client.get(root + "/attempts/" + attempt["id"]).json()

    command = [
        "python3",
        "-c",
        "from pathlib import Path; assert Path('factory-proof.txt').read_text().strip()=='verified'",
    ]
    assert client.put(root + "/checks", json={"checks": [command]}).status_code == 200
    run = create_run(
        client,
        project,
        runtime="agensh",
        timeout=150,
        duration=240,
        token_limit=budget,
        reservation_tokens=min(20000, budget),
        on_exhaustion="stop",
    )
    item = task(
        client,
        project,
        title="Add a smoke test marker",
        description="Small empty fixture repo. First read README.md and check git status. Then create a plain text file factory-proof.txt with one line 'verified'. No other changes. Do not commit, use the network or start another agent. Finish promptly.",
        criteria="Only factory-proof.txt is added and contains verified on one line.",
    )
    attempt = dispatch_run(client, project, run, item).json()
    assert action(client, project, run, "start").status_code == 202
    worker = Runner(settings)
    try:
        deadline = time.monotonic() + 200
        wait_for(
            worker,
            lambda: (
                view()["status"] not in ("queued", "running")
                or latest(client, project, run)["state"] == "failed"
            ),
            deadline,
        )
        worker.tick()
        result = view()
        current = latest(client, project, run)
        report = client.get(root + "/usage", params={"run_id": run["id"]}).json()
        print(
            json.dumps(
                {
                    "case": expect,
                    "run": current["id"],
                    "attempt": result["id"],
                    "state": current["state"],
                    "reason": current["reason"],
                    "generation": result["generation"],
                    "native_session": bool(result["native_session"]),
                    "runtime": current["preflight"],
                    "base": result["base_sha"],
                    "head": result["head_sha"],
                    "status": result["status"],
                    "measured": report["measured_requests"],
                    "tokens": report["budget_tokens"],
                    "models": sorted(set(g["model"] for g in report["groups"])),
                },
                sort_keys=True,
            )
        )
        assert result["status"] == expect, (result["error"], current["reason"])
        assert result["generation"] and result["native_session"] and result["command"]["received_at"]
        assert report["available"] and report["budget_tokens"] > 0
        assert all(g["model"] != "unknown" for g in report["groups"] if g["measured"])
        assert len(client.get(root + "/attempts").json()) == 1
        assert not (repository / "factory-proof.txt").exists()
        path = settings.data / "attempts" / result["id"]
        assert json.loads((path / "execution.receipt").read_text())["generation"] == result["generation"]
        granted = json.loads((path / "execution.receipt").read_text())
        observed = json.loads((path / "acp" / "receipt.json").read_text())
        assert all(observed[k] == v for k, v in granted.items())
        assert observed["native_session"] == result["native_session"]
        if expect == "cancelled":
            wait_for(worker, lambda: latest(client, project, run)["state"] == "stopped", deadline)
            assert latest(client, project, run)["reason"] == "tokens"
            assert not result["head_sha"] and (path / "work").is_dir()
        else:
            assert result["head_sha"] != result["base_sha"] and result["checks"][0]["exit_code"] == 0
            assert json.loads((path / "acp" / "receipt.json").read_text())["state"] == "completed"
            assert client.get(root + "/progress").json()["accepted"] == 0
            assert action(client, project, current, "stop").status_code == 202
            wait_for(worker, lambda: latest(client, project, run)["state"] == "stopped", deadline)
    finally:
        worker.stopping.set()
        worker.pool.shutdown()
        worker.engine.dispose()


def test_real_direct_codex_dispatch(client, project, settings, repository):
    """Prove the runtime selected outside a Project Run, including worker login and receipts."""
    from dataclasses import replace

    from conftest import dispatch

    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("one live session on disposable SQLite")
    root = "/api/projects/" + project["id"]
    check = [
        "python3",
        "-c",
        "from pathlib import Path; assert Path('result.txt').read_text().strip()=='accepted'",
    ]
    client.put(root + "/checks", json={"checks": [check]}).raise_for_status()
    item = task(
        client,
        project,
        title="Record the direct worker verification",
        description="In this temporary Git repo, add result.txt with the single word accepted. Leave all other files alone. No network, subagents or commits. Finish promptly.",
        criteria="The new file result.txt contains accepted on one line.",
    )
    worker = Runner(replace(settings, timeout=160))
    try:
        worker.observe_harness()
        worker.tick()
        assert client.get("/api/system").json()["codex_available"] is True
        attempt = dispatch(client, project, item, runtime="codex").raise_for_status().json()
        path = root + "/attempts/" + attempt["id"]

        def current():
            return client.get(path).raise_for_status().json()

        wait_for(worker, lambda: current()["status"] not in ("queued", "running"), time.monotonic() + 200)
        result = current()
        assert result["status"] == "review", result["error"]
        assert result["generation"] and result["command"]["received_at"]
        trace = client.get(path + "/session").raise_for_status().json()
        assert trace["native_session"] == result["native_session"] and trace["native_session"]
        assert trace["state"] == "stopped" and trace["turn_count"] == 1
        assert trace["coverage"] == "observed" and trace["turns"][0]["stop"] == "completed"
        assert result["head_sha"] != result["base_sha"]
        assert result["checks"][0]["head_sha"] == result["head_sha"]
        assert result["checks"][0]["exit_code"] == 0
        assert not (repository / "result.txt").exists()
        report = client.get(root + "/usage").raise_for_status().json()
        assert report["measured_requests"] and report["budget_tokens"] > 0
        print("Direct worker", attempt["id"], result["head_sha"], report["budget_tokens"], "tokens")
        assert dispatch(client, project, item, runtime="codex").json()["id"] == result["id"]
        assert len(client.get(root + "/attempts").json()) == 1
        assert client.get(root + "/progress").json()["accepted"] == 0
        client.post(
            path + "/accept",
            json={"head_sha": result["head_sha"], "reason": "Reviewed the marker and check output"},
        ).raise_for_status()
        assert current()["status"] == "accepted"
        assert client.get(root + "/progress").json()["accepted"] == 1
        assert not (repository / "result.txt").exists()
    finally:
        worker.stopping.set()
        worker.pool.shutdown()
        worker.engine.dispose()
