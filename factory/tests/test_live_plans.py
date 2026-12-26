"""Two opt-in Codex ACP turns on a disposable repository. Never approves the proposed work."""

import json
import os
import time
import uuid

import pytest
from test_live_factory import wait_for
from test_runs import action, create_run, latest

from agensh_factory.gitops import git
from agensh_factory.runner import Runner


@pytest.mark.skipif(os.getenv("FACTORY_LIVE_PLANNER") != "1", reason="two billable planner turns")
def test_live_clarification_and_evidence(client, settings, repository):
    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("use a disposable SQLite database only")
    marker = "demo_" + uuid.uuid4().hex[:7]
    (repository / "README.md").write_text(
        f"This is the {marker} invoice service. Include the exact service identifier in your plan.\n"
        "The product owner must choose the default currency before implementation.\n"
        "Available currency codes are EUR and GBP. Use Python and standard library unittest.\n"
    )
    (repository / "invoice.py").write_text("def total(lines):\n    return sum(lines)\n")
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "Invoice service")
    head = git(repository, "rev-parse", "HEAD")
    project = (
        client.post(
            "/api/projects",
            json=dict(
                name="Planner proof", repository=str(repository), checks=[["python3", "-B", "-m", "unittest"]]
            ),
        )
        .raise_for_status()
        .json()
    )
    root = "/api/projects/" + project["id"]
    run = create_run(client, project, runtime="agensh", timeout=150, duration=480)
    worker = Runner(settings)
    try:
        action(client, project, run, "start").raise_for_status()
        worker.tick()
        assert latest(client, project, run)["state"] == "running"
        goal = (
            "Add currency-aware invoice totals and regression tests. Follow the decisions required by README.md. "
            "Inspect README.md and invoice.py only. Include the exact service identifier and chosen currency "
            "in your summary. Separate implementation and regression tests into two dependent tasks."
        )
        plan = (
            client.post(
                root + "/plans", json=dict(run_id=run["id"], goal=goal, idempotency_key="live-invoice-goal")
            )
            .raise_for_status()
            .json()
        )
        path = root + "/plans/" + plan["id"]

        def after_turn():
            def read():
                return client.get(path).raise_for_status().json()

            wait_for(
                worker,
                lambda: read()["items"][0]["status"] not in ("assigned", "running"),
                time.monotonic() + 180,
            )
            result = read()
            item = result["items"][0]
            assert item["base_sha"] == head
            usage = (
                client.get(root + "/usage", params={"attempt_id": item["attempt_id"]})
                .raise_for_status()
                .json()
            )
            assert usage["budget_tokens"] > 0 and not usage["missing_usage"]
            print(
                "Planner",
                item["status"],
                usage["budget_tokens"],
                "tokens",
                usage["cached_tokens"],
                "cached",
                flush=True,
            )
            return result

        pending = after_turn()["items"][0]
        assert pending["status"] == "question"
        assert (
            "currency" in pending["dialogue"][0]["question"].lower()
            or "EUR" in pending["dialogue"][0]["question"]
        )
        client.post(
            path + "/answers",
            json={
                "attempt_id": pending["attempt_id"],
                "answer": "Use GBP. Keep a plain numeric total and include the code when displaying it. No further decisions.",
            },
        ).raise_for_status()
        ready = after_turn()
        assert ready["state"] == "review" and len(ready["steps"]) == 2
        assert (
            marker in json.dumps(ready["summary"]) and "GBP" in json.dumps(ready["steps"]) + ready["summary"]
        )
        assert ready["steps"][1]["depends_on"] == [1]
        assert len(ready["items"]) == len(client.get(root + "/tasks").json()) == 1
        assert len(client.get(root + "/attempts").json()) == 2
        assert not git(repository, "status", "--porcelain") and git(repository, "rev-parse", "HEAD") == head
    finally:
        worker.stopping.set()
        worker.pool.shutdown()
        worker.engine.dispose()
