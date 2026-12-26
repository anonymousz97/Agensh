"""Opt-in native integration on disposable Git input. No auth changes, shared projects or pushes."""

import os
import time
from dataclasses import replace

import pytest
from conftest import task
from test_agents import configure
from test_runs import action, create_run, dispatch_run, latest
from test_session_ingestion import read

from agensh_factory.runner import Runner


@pytest.mark.skipif(os.getenv("FACTORY_LIVE_ANTIGRAVITY") != "1", reason="two billable Antigravity turns")
def test_parallel_native_profiles(settings, client, project, repository):
    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("only use disposable local SQLite")
    profiles = os.environ["FACTORY_LIVE_MGY_PROFILES"].split(",")
    model = os.environ["FACTORY_LIVE_AGY_MODEL"]
    assert len(profiles) == len(set(profiles)) == 2 and all(profiles)
    root = "/api/projects/" + project["id"]
    worker = Runner(
        replace(
            settings,
            agy_binary=os.getenv("FACTORY_AGY_BINARY", "agy"),
            mgy_binary=os.getenv("FACTORY_MGY_BINARY", "mgy"),
        )
    )
    try:
        worker.observe_antigravity()
        worker.tick()
        catalog = client.get(root + "/agents").raise_for_status().json()["antigravity"]
        assert all(
            any(p["name"] == name and any(m["id"] == model for m in p["models"]) for p in catalog["profiles"])
            for name in profiles
        )
        configure(client, project, profiles={"helper": {"permissions": "read-only"}}).raise_for_status()
        runs = []
        for name in profiles:
            run = create_run(
                client, project, runtime="antigravity", mgy_profile=name, model=model, timeout=150
            )
            action(client, project, run, "start").raise_for_status()
            worker.tick()
            assert latest(client, project, run)["state"] == "running"
            runs.append(run)
        items = [
            task(
                client,
                project,
                title="Create result.txt with the word verified",
                criteria="Only add result.txt containing verified. Use the file tool. No shell, network or commits.",
            ),
            task(
                client,
                project,
                title="Inspect README.md using only the file read tool",
                criteria="Report its first line. No changes, commands or network.",
                agent={"role": "helper"},
            ),
        ]
        attempts = [
            dispatch_run(client, project, r, t).raise_for_status().json()
            for r, t in zip(runs, items, strict=True)
        ]
        deadline = time.monotonic() + 210
        while time.monotonic() < deadline:
            worker.tick()
            rows = [client.get(root + "/attempts/" + a["id"]).raise_for_status().json() for a in attempts]
            if all(a["status"] not in ("running", "queued") for a in rows):
                break
            time.sleep(0.25)
        for i, row in enumerate(rows):
            usage = client.get(root + "/usage", params={"attempt_id": row["id"]}).raise_for_status().json()
            trace = read(client, project, row)
            print(i + 1, row["status"], usage["budget_tokens"], trace["event_count"], flush=True)
            assert row["status"] == "review", row["error"]
            assert row["native_session"] and row["checks"][0]["exit_code"] == 0
            assert trace["turn_count"] == 1 and trace["coverage"] == "observed"
            assert usage["budget_tokens"] > 0 and usage["missing_usage"] == 0
            assert {g["model"] for g in usage["groups"] if g["measured"]} == {model}
            output = settings.data / "attempts" / row["id"] / "work/result.txt"
            if i:
                assert row["base_sha"] == row["head_sha"] and not output.exists()
            else:
                assert row["base_sha"] != row["head_sha"] and output.read_text().strip() == "verified"
        assert max(r["started_at"] for r in rows) < min(r["ended_at"] for r in rows)
        assert len({r["native_session"] for r in rows}) == 2
        assert not (repository / "result.txt").exists()
    finally:
        worker.stopping.set()
        worker.pool.shutdown()
        worker.engine.dispose()


@pytest.mark.skipif(
    os.getenv("FACTORY_LIVE_ANTIGRAVITY") != "1", reason="billable Antigravity author and tester"
)
def test_native_independent_file_review(settings, client, project, repository):
    from test_live_factory import wait_for

    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("only use disposable local SQLite")
    profile = os.environ["FACTORY_LIVE_MGY_PROFILES"].split(",")[0]
    model = os.environ["FACTORY_LIVE_AGY_MODEL"]
    root = "/api/projects/" + project["id"]
    worker = Runner(
        replace(
            settings,
            agy_binary=os.getenv("FACTORY_AGY_BINARY", "agy"),
            mgy_binary=os.getenv("FACTORY_MGY_BINARY", "mgy"),
        )
    )
    try:
        worker.observe_antigravity()
        worker.tick()
        check = "from pathlib import Path; assert Path('result.txt').read_text().strip()=='verified'"
        client.put(root + "/checks", json={"checks": [["python3", "-c", check]]}).raise_for_status()
        run = create_run(
            client,
            project,
            runtime="antigravity",
            mgy_profile=profile,
            model=model,
            timeout=180,
            duration=960,
            workflow="verified",
        )
        action(client, project, run, "start").raise_for_status()
        worker.tick()
        assert latest(client, project, run)["state"] == "running"
        item = task(
            client,
            project,
            title="Add a verification marker in result.txt",
            criteria="Only add result.txt containing verified. Use the file tool. No shell, network or commits. Reviewer must confirm by reading result.txt and README.md.",
            agent={"role": "developer", "kind": "feature"},
        )
        author = dispatch_run(client, project, run, item).raise_for_status().json()

        def history():
            return client.get(root + "/attempts", params=dict(run_id=run["id"])).raise_for_status().json()

        def ready():
            current = history()[0]
            assert current["status"] not in ("failed", "cancelled", "question", "blocked", "unknown"), (
                current["error"]
            )
            return current["status"] == "review"

        wait_for(worker, ready, time.monotonic() + 860)
        last, *_, first = history()
        assert first["id"] == author["id"] and first["status"] == "tested"
        assert last["agent_role"] == "tester" and last["agent_profile"]["permissions"] == "read-only"
        assert last["native_session"] and first["native_session"] != last["native_session"]
        assert last["flow"]["verdict"] == "pass" and last["checks"][0]["exit_code"] == 0
        assert last["head_sha"] == last["flow"]["head_sha"]
        assert not (repository / "result.txt").exists()
        usage = client.get(root + "/usage", params={"run_id": run["id"]}).raise_for_status().json()
        assert usage["budget_tokens"] > 0 and usage["missing_usage"] == 0
        print("Antigravity independent review", len(history()), usage["budget_tokens"], last["head_sha"])
    finally:
        worker.stopping.set()
        worker.pool.shutdown()
        worker.engine.dispose()
