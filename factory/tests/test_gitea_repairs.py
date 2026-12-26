"""Exercise automatic check repair against the run's real, disposable Gitea."""

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent

import pytest
from conftest import task
from repair_fixture import install
from test_delivery import base, service
from test_integration import request, reviewer
from test_runs import dispatch_run

from agensh_factory import stack
from agensh_factory.forge import Refused
from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Project, Run

MODEL = "gpt-6.2-sol"
CONTEXTS = ("factory/current-base", "factory/acceptance", "factory/review")
GITEA_DISABLED = os.getenv("FACTORY_TEST_GITEA") != "1"
PAID_DISABLED = os.getenv("FACTORY_LIVE_GITEA_REPAIR") != "1"

BRIEF = """This is a staged-rollout QA fixture. Follow the single step for this assignment:
- On the initial checkout (implementation.txt absent), create implementation.txt with the digit 1
  and first-change.txt with the text 'preserve this change'.
- On a Factory repair checkout, read implementation.txt and increase its value by exactly one.
  Keep first-change.txt intact. The rollout deliberately allows only one increment per assignment,
  even if the acceptance gate reports a higher target. Do not try further steps in the same turn.
Only edit these two files. Do not modify checks, commit, push, use network tools or delegate."""


def suite(required):
    return [
        [
            "python3",
            "-c",
            dedent(f"""\
                from pathlib import Path
                state = Path("implementation.txt")
                if state.exists():
                    stage = int(state.read_text())
                    if stage != {required}:
                        print(f"Acceptance failure: rollout stage {{stage}}, expected {required}")
                        raise SystemExit(1)
                print("Rollout gate passed")
            """),
        ],
        [
            "python3",
            "-c",
            dedent(
                r"""
                from pathlib import Path
                assert Path("README.md").read_text() == "baseline\n"
                assert sorted(p.name for p in Path(".").iterdir() if p.name != ".git") in (
                    ["README.md"], ["README.md", "first-change.txt", "implementation.txt"]
                )
                if Path("implementation.txt").exists():
                    assert Path("first-change.txt").read_text().strip() == "preserve this change"
                print("Source and rollout marker verified")
                """
            ).strip(),
        ],
    ]


@pytest.fixture
def tmp_path(tmp_path_factory):
    # Conftest's source and state fixtures inherit this lifetime, including Gitea credentials.
    with TemporaryDirectory(dir=tmp_path_factory.getbasetemp(), prefix="repair-") as directory:
        yield Path(directory).resolve()


def test_rollout_check_fixture(tmp_path):
    for stage, expected in ((None, 0), (1, 1), (2, 1), (3, 0)):
        (tmp_path / "README.md").write_text("baseline\n")
        if stage is not None:
            (tmp_path / "implementation.txt").write_text(str(stage))
            (tmp_path / "first-change.txt").write_text("preserve this change\n")
        codes = [
            subprocess.run([sys.executable, *command[1:]], cwd=tmp_path, check=False).returncode
            for command in suite(3)
        ]
        assert codes == [expected, 0]
    repair_gate = suite(4)[0]
    assert subprocess.run([sys.executable, *repair_gate[1:]], cwd=tmp_path, check=False).returncode == 1


@pytest.fixture
def local_docker(monkeypatch):
    endpoint = os.getenv("DOCKER_HOST")
    if os.getenv("DOCKER_CONTEXT") or not endpoint:
        endpoint = stack.docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    assert endpoint.startswith("unix:///"), "Repair smoke requires a local Docker Unix socket"
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", endpoint)
    # Keep Git's loopback traffic local even if the host has an HTTP proxy configured.
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")


def run_attempt(runner, client, path):
    runner.tick()
    [future] = runner.futures
    future.result(timeout=240)
    return client.get(path).raise_for_status().json()


def assert_checks(client, path, row, commands, stage, passed):
    checks = row["checks"]
    assert [c["command"] for c in checks] == commands
    manifest = client.get(path + "/evidence").raise_for_status().json()
    assert manifest["pull"] == row["delivery"]["pull"]
    entries = {(c["kind"], c["position"]): c for c in manifest["checks"]}
    assert len(manifest["checks"]) == len(entries) == 4
    for kind, sha, codes in (
        ("base", row["base_sha"], [0, 0]),
        ("head", row["head_sha"], [int(not passed), 0]),
    ):
        results = row["delivery"]["base_checks"] if kind == "base" else checks
        assert [(c["head_sha"], c["exit_code"], c["source"]) for c in results] == [
            (sha, code, "docker") for code in codes
        ]
        gate = (
            "Rollout gate passed" if codes[0] == 0 else f"Acceptance failure: rollout stage {stage}, expected"
        )
        for position, (code, marker) in enumerate(
            zip(codes, [gate, "Source and rollout marker verified"], strict=True)
        ):
            entry = entries[kind, position]
            assert (entry["head_sha"], entry["exit_code"], entry["source"], entry["trust"]) == (
                sha,
                code,
                "docker",
                "runner",
            )
            log = client.get(f"{path}/evidence/{entry['id']}").raise_for_status().json()["text"]
            assert marker in log


def assert_pull(forge, row, passed):
    number = row["delivery"]["pull"]
    pull = forge.get(f"/pulls/{number}")
    assert (pull["base"]["ref"], pull["base"]["sha"]) == ("main", row["base_sha"])
    assert (pull["head"]["ref"], pull["head"]["sha"]) == (row["branch"], row["head_sha"])
    assert pull["state"] == ("open" if passed else "closed") and pull["merged"] is False
    combined = forge.get(f"/commits/{row['head_sha']}/status")
    assert combined["sha"] == row["head_sha"]
    statuses = {status["context"]: status["status"] for status in combined["statuses"]}
    assert statuses == dict(
        zip(CONTEXTS, ("success", "success" if passed else "failure", "pending"), strict=True)
    )
    assert forge.get(f"/pulls/{number}/reviews") == []


@pytest.mark.skipif(GITEA_DISABLED, reason="Set FACTORY_TEST_GITEA=1 for local Docker Gitea")
@pytest.mark.parametrize("settings", ["sqlite"], indirect=True)
@pytest.mark.parametrize(
    ("required", "paid"),
    [
        pytest.param(3, False, id="second-repair-passes"),
        pytest.param(4, False, id="two-repairs-exhausted"),
        pytest.param(
            3,
            True,
            id="gpt-6.2-sol",
            marks=pytest.mark.skipif(PAID_DISABLED, reason="Set FACTORY_LIVE_GITEA_REPAIR=1 for paid Codex"),
        ),
    ],
)
def test_gitea_check_repair(client, settings, repository, local_docker, required, paid):
    commands = suite(required)
    project = (
        client.post(
            "/api/projects",
            json={
                "name": "Staged rollout repair QA",
                "repository": str(repository),
                "checks": commands,
                "require_pr": True,
            },
        )
        .raise_for_status()
        .json()
    )
    root = base(project)
    peer = reviewer(client, project)
    original = resolve(repository, "HEAD")
    settings = replace(settings, codex_binary="codex" if paid else install(settings.data))
    model = MODEL if paid else "fixture-primary"
    rows = []
    with service(
        client,
        project,
        settings,
        runtime="codex",
        model=model,
        timeout=120,
        workers=1,
        duration=960,
        token_limit=360000,
        reservation_tokens=20000,
        on_exhaustion="stop",
    ) as (runner, run):
        with runner.sessions() as db:
            forge_run = db.get(Run, run["id"])
            mirror = mirror_path(settings, db.get(Project, project["id"]))
        item = task(
            client,
            project,
            title="Stage the rollout",
            description=BRIEF,
            criteria=f"Rollout stage {required} with the original marker preserved across repairs.",
        )
        dependent = task(client, project, title="Verify rollout after acceptance", dependencies=[item["id"]])
        first = dispatch_run(client, project, run, item).raise_for_status().json()

        def history():
            return list(
                reversed(
                    client.get(root + "/attempts", params={"run_id": run["id"]}).raise_for_status().json()
                )
            )

        with stack.connect(settings, forge_run) as forge:
            for stage in (1, 2, 3):
                attempts = history()
                assert len(attempts) == stage and attempts[-1]["status"] == "queued"
                queued = attempts[-1]
                path = f"{root}/attempts/{queued['id']}"
                row = run_attempt(runner, client, path)
                usage = (
                    client.get(root + "/usage", params={"attempt_id": row["id"]}).raise_for_status().json()
                )
                print(
                    json.dumps(
                        {
                            "attempt": row["id"],
                            "stage": stage,
                            "status": row["status"],
                            "base": row["base_sha"],
                            "head": row["head_sha"],
                            "pr": (row["delivery"] or {}).get("pull"),
                            "budget_tokens": usage["budget_tokens"] if usage["available"] else None,
                            "estimated_cost": usage["cost"] if paid else None,
                        }
                    )
                )
                passed = stage == required
                expected = "review" if passed else "question" if stage == 3 else "failed"
                assert row["status"] == expected, (stage, row["status"], row["error"])
                assert usage["measured_requests"] == 1 and usage["budget_tokens"] > 0
                assert row["task_id"] == item["id"] and row["run_id"] == run["id"]
                assert row["command"]["received_at"] and row["native_session"]
                assert row["agent_profile"]["model"] == model
                assert row["base_sha"] == original and row["head_sha"] != original
                assert git(mirror, "show", row["head_sha"] + ":implementation.txt") == str(stage)
                if rows:
                    previous = rows[-1]
                    assert row["repair"] == dict(
                        round=stage - 1,
                        continued=False,
                        previous_id=previous["id"],
                        source_id=previous["id"],
                        base_sha=original,
                        head_sha=previous["head_sha"],
                    )
                    assert row["agent_profile"] == previous["agent_profile"]
                    parent = previous["head_sha"]
                else:
                    assert row["id"] == first["id"] and row["repair"] is None
                    parent = original
                assert resolve(mirror, row["head_sha"] + "^") == parent
                assert resolve(mirror, row["branch"]) == forge.head(row["branch"]) == row["head_sha"]
                assert row["delivery"]["state"] == ("review" if passed else "blocked")
                assert_checks(peer, path, row, commands, stage, passed)
                assert_pull(forge, row, passed)
                if not passed:
                    assert request(peer, project, row, row["head_sha"]).status_code == 409
                assert resolve(mirror, "main") == forge.head("main") == original
                assert client.get(root + "/progress").raise_for_status().json()["accepted"] == 0
                assert dispatch_run(client, project, run, dependent, key="dependent-gate").status_code == 409
                rows.append(row)

            # Check the outbox before advancing the worker again, especially on the paid path.
            expected_ids = [row["id"] for row in rows]
            assert [row["id"] for row in history()] == expected_ids
            # Several idle ticks expose delayed requeue or auto-merge.
            for _ in range(3):
                runner.tick()
                assert not runner.futures
                assert [row["id"] for row in history()] == expected_ids
            assert len({row["generation"] for row in rows}) == 3
            pull_numbers = {row["delivery"]["pull"] for row in rows}
            assert len(pull_numbers) == 3
            assert {pull["number"] for pull in forge.get("/pulls", params={"state": "all"})} == pull_numbers
            assert all(row["delivery"]["issue"] == rows[0]["delivery"]["issue"] for row in rows)
            assert resolve(mirror, "main") == forge.head("main") == original

            last = rows[-1]
            head = last["head_sha"]
            number = last["delivery"]["pull"]
            if last["status"] == "question":
                assert last["repair_waiting"]
                [question] = client.get("/api/pending-plan-questions").raise_for_status().json()["questions"]
                assert question["attempt_id"] == last["id"] and question["kind"] == "repair"
                evidence = (
                    client.get(f"{root}/attempts/{last['id']}/repair-question").raise_for_status().json()
                )
                assert evidence["head_sha"] == head and evidence["blocked"] is None
                assert evidence["failures"][0]["position"] == 1
                assert "rollout stage 3, expected 4" in evidence["failures"][0]["excerpt"]
            else:
                # CI success still leaves Gitea's own merge gate and Factory approval gate closed.
                assert_pull(forge, last, True)
                with pytest.raises(Refused, match=r"HTTP (403|405|409|422|423)\b"):
                    forge.request(
                        "POST",
                        f"/pulls/{number}/merge",
                        data={
                            "Do": "fast-forward-only",
                            "head_commit_id": head,
                            "force_merge": False,
                            "merge_when_checks_succeed": False,
                            "delete_branch_after_merge": False,
                        },
                    )
                assert request(client, project, last, head).status_code == 409
                assert request(peer, project, last, rows[1]["head_sha"]).status_code == 409
                assert resolve(mirror, "main") == forge.head("main") == original
                assert request(peer, project, last, head).status_code == 202
                assert resolve(mirror, "main") == forge.head("main") == original
                runner.tick()
                accepted = client.get(f"{root}/attempts/{last['id']}").raise_for_status().json()
                assert accepted["task_accepted"] and accepted["review"]["actor"] == "alice"
                assert accepted["delivery"]["receipt"]["merge_sha"] == head
                pull = forge.get(f"/pulls/{number}")
                assert pull["merged"] is True and pull["merge_commit_sha"] == head
                [approval] = forge.get(f"/pulls/{number}/reviews")
                assert approval["state"] == "APPROVED" and approval["commit_id"] == head
                assert approval["user"]["login"] != forge.owner["username"]
                assert resolve(mirror, "main") == forge.head("main") == head
                assert client.get(root + "/progress").raise_for_status().json()["accepted"] == 1
                for failed in rows[:-1]:
                    rejected = forge.get(f"/pulls/{failed['delivery']['pull']}")
                    assert rejected["state"] == "closed" and rejected["merged"] is False

            assert resolve(repository, "HEAD") == original and not git(repository, "status", "--porcelain")
            report = client.get(root + "/usage", params={"run_id": run["id"]}).raise_for_status().json()
            print(
                json.dumps(
                    {
                        "run": run["id"],
                        "model": model,
                        "paid": paid,
                        "baseline": original,
                        "final_main": forge.head("main"),
                        "measured_records": report["measured_requests"],
                        "input_tokens": report["input_tokens"],
                        "output_tokens": report["output_tokens"],
                        "cached_tokens": report["cached_tokens"],
                        "budget_tokens": report["budget_tokens"],
                        "estimated_cost": report["cost"] if paid else None,
                        "cost_reason": report["cost_reason"] if paid and not report["cost"] else None,
                    }
                )
            )
            assert report["budget_tokens"] == report["input_tokens"] + report["output_tokens"]
            assert report["measured_requests"] >= 3 and report["budget_tokens"] > 0
            if not paid:
                assert report["budget_tokens"] == 42

    assert not any(stack.owned(forge_run).values())
