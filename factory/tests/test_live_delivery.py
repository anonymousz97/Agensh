"""Paid end-to-end acceptance on a throwaway project, logged-in Codex and real Docker services."""

import json
import os
import time

import pytest
from conftest import task
from test_delivery import base, service
from test_integration import detail, request, reviewer
from test_live_factory import wait_for
from test_runs import action, dispatch_run, latest

from agensh_factory.gitops import resolve

pytestmark = pytest.mark.skipif(
    os.getenv("FACTORY_LIVE_CODEX") != "1" or os.getenv("FACTORY_TEST_GITEA") != "1",
    reason="Opt in to live paid Codex calls and disposable Gitea with both switches",
)


def test_real_pr_acceptance_failed_checks_and_concurrent_base(client, project, settings, repository):
    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("Live smoke runs once on the disposable SQLite project")
    root = base(project)
    original = resolve(repository, "HEAD")
    peer = reviewer(client, project)
    check = [
        "python3",
        "-c",
        "from pathlib import Path; assert Path('README.md').is_file(); assert not Path('blocked.txt').exists(); assert all(p.read_text().strip()=='verified' for p in Path().glob('*.txt'))",
    ]
    assert client.put(root + "/checks", json={"checks": [check]}).status_code == 200
    with service(
        client,
        project,
        settings,
        runtime="agensh",
        timeout=160,
        duration=630,
        token_limit=480000,
        reservation_tokens=30000,
        on_exhaustion="stop",
    ) as (runner, run):
        deadline = time.monotonic() + 620
        accepted = []
        print("run", run["id"], run["preflight"])
        for index, filename in enumerate(("first.txt", "second.txt", "blocked.txt")):
            brief = task(
                client,
                project,
                title="Create " + filename,
                description=f"Small test fixture. Add exactly one plain text file {filename} with the single line verified. Do not change anything else. Do not commit, use the network or start another agent. Check the content and finish promptly.",
                criteria=f"{filename} exists with the single line verified. The runner checks delivery policy separately.",
            )
            queued = dispatch_run(client, project, run, brief, key="real-delivery-" + str(index)).json()
            wait_for(
                runner,
                lambda queued=queued: detail(client, project, queued)["status"] not in ("queued", "running"),
                deadline,
            )
            current = detail(client, project, queued)
            print(
                "delivery",
                json.dumps(
                    {k: current.get(k) for k in ("id", "generation", "base_sha", "head_sha", "status")}
                ),
                "pr",
                (current.get("delivery") or {}).get("pull"),
            )
            assert current["status"] == ("failed" if index == 2 else "review"), current["error"]
            assert (
                current["native_session"]
                and current["command"]["received_at"]
                and current["delivery"]["pull"]
            )
            assert current["base_sha"] == original and current["head_sha"] != original
            evidence_url = root + "/attempts/" + current["id"] + "/evidence"
            manifest = peer.get(evidence_url).json()
            assert manifest["agent"]["trust"] == "agent" and manifest["agent"]["state"] == "available"
            assert manifest["archive"]["events"] > 0 and manifest["archive"]["closed_at"]
            assert {c["kind"] for c in manifest["checks"] if c["trust"] == "runner"} == {"base", "head"}
            assert all(peer.get(evidence_url + "/" + c["id"]).status_code == 200 for c in manifest["checks"])
            assert not (repository / filename).exists()
            if index < 2:
                accepted.append(current)
            else:
                assert current["delivery"]["state"] == "blocked" and current["checks"][0]["exit_code"] != 0
                assert request(peer, project, current, current["head_sha"]).status_code == 409
        assert client.get(root + "/progress").json()["accepted"] == 0
        for item in accepted:
            result = request(peer, project, item, item["head_sha"])
            assert result.status_code == 202, result.text
        first, second = accepted
        runner.tick()
        success = detail(peer, project, first)
        assert success["status"] == "accepted", success["delivery"]
        assert success["delivery"]["receipt"]["merge_sha"] == first["head_sha"]
        runner.tick()
        stale = detail(peer, project, second)
        assert stale["status"] == "review" and "changed" in stale["delivery"]["error"]
        assert client.get(root + "/progress").json()["accepted"] == 1
        report = client.get(root + "/usage", params={"run_id": run["id"]}).json()
        print(
            "verified",
            success["delivery"]["receipt"],
            "second",
            stale["delivery"]["error"],
            "tokens",
            report["budget_tokens"],
            "requests",
            report["measured_requests"],
            "models",
            sorted({g["model"] for g in report["groups"]}),
        )
        assert report["budget_tokens"] > 0 and report["measured_requests"] >= 3
        assert all(g["model"] != "unknown" for g in report["groups"] if g["measured"])
        assert resolve(repository, "HEAD") == original
        assert action(client, project, latest(client, project, run), "stop").status_code == 202
        wait_for(runner, lambda: latest(client, project, run)["state"] == "stopped", deadline)
