"""Opt-in proof using two listed Codex models, separate leases, and a disposable repository."""

import json
import os
import time

import pytest
from conftest import task
from test_agents import configure
from test_live_factory import wait_for
from test_runs import action, create_run, dispatch_run, latest

from agensh_factory.runner import Runner


@pytest.mark.skipif(os.getenv("FACTORY_LIVE_CODEX") != "1", reason="two paid Codex profile assignments")
def test_live_profile_routing(client, project, settings, repository):
    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("one disposable deployment only")
    root = "/api/projects/" + project["id"]
    worker = Runner(settings)
    try:
        worker.tick()
        worker.observe_harness()
        worker.tick()
        registry = client.get(root + "/agents").raise_for_status().json()["registry"]
        models = [m["id"] for m in registry["models"] if "low" in m["efforts"]]
        assert len(models) >= 2, "Requires two available models with low effort"
        profiles = {
            "default": {"effort": "low", "timeout": 140},
            "main": {"model": models[0], "permissions": "read-only"},
            "helper": {"model": models[-1], "runtime": "codex", "instructions": "Write exactly approved."},
        }
        configure(client, project, profiles=profiles).raise_for_status()
        run = create_run(client, project, runtime="auto", workers=2, timeout=160)
        items = [
            task(
                client,
                project,
                title="Inspect the README",
                criteria="Report only the first line. No changes.",
            ),
            task(
                client,
                project,
                title="Create result.txt with the specified single word",
                criteria="Only result.txt is added. It contains approved. Do not commit.",
                agent={"role": "helper"},
            ),
        ]
        attempts = [dispatch_run(client, project, run, item).raise_for_status().json() for item in items]
        assert [a["runtime"] for a in attempts] == ["agensh", "codex"]
        assert [a["agent_profile"]["model"] for a in attempts] == [models[0], models[-1]]
        action(client, project, run, "start").raise_for_status()

        def current(a):
            return client.get(root + "/attempts/" + a["id"]).raise_for_status().json()

        wait_for(
            worker,
            lambda: (
                all(current(a)["status"] not in ("queued", "running") for a in attempts)
                or latest(client, project, run)["state"] == "failed"
            ),
            time.monotonic() + 200,
        )
        for a in attempts:
            result = current(a)
            report = client.get(root + "/usage", params={"attempt_id": a["id"]}).raise_for_status().json()
            observed = {g["model"] for g in report["groups"] if g["measured"]}
            print(
                result["agent_role"],
                result["runtime"],
                a["agent_profile"]["model"],
                result["status"],
                sorted(observed),
                report["budget_tokens"],
                flush=True,
            )
            assert result["status"] == "review", result["error"]
            assert result["native_session"] and result["checks"][0]["exit_code"] == 0
            assert report["budget_tokens"] > 0
            directory = settings.data / "attempts" / a["id"]
            if a["agent_role"] == "main":
                assert result["head_sha"] == result["base_sha"] and observed == {models[0]}
                manifest = json.loads((directory / "acp/assignment.json").read_text())
                assert manifest["effort"] == "low" and manifest["timeout"] == 140
            else:
                assert result["head_sha"] != result["base_sha"]
                assert (directory / "work/result.txt").read_text().strip() == "approved"
        assert not (repository / "result.txt").exists()
    finally:
        worker.stopping.set()
        worker.pool.shutdown()
        worker.engine.dispose()
