"""Paid opt-in, from a single goal to a protected PR. No CLI substitute or checkout edits."""

import os
import time

import pytest
from sqlalchemy import select
from test_delivery import base, service
from test_integration import detail, request, reviewer
from test_live_factory import wait_for

from agensh_factory import stack
from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Attempt, Delivery, Project, Run, Task

pytestmark = pytest.mark.skipif(
    os.getenv("FACTORY_LIVE_CODEX") != "1" or os.getenv("FACTORY_TEST_GITEA") != "1",
    reason="Opt in to real paid Codex and disposable Gitea",
)

GOAL = """Build a tiny Python 3 weekday report helper in exactly two dependent tasks.
1. Add weekday.py and unittest coverage. is_weekend(day) accepts integers 1 through 7
(Monday through Sunday), returns True only for 6 and 7, and raises ValueError for every
other integer. No requirements for non-integers.
2. After step 1, add report.py and its own tests. Running python3 report.py 7 prints
weekend and python3 report.py 1 prints weekday. Use the step 1 helper for all valid
integer arguments. No other input required. Write standard-library-only code.
Keep README.md intact. Do not add CI configuration or commit generated files.
Each step has complete requirements. Use developer for both steps."""

SUITE = """from pathlib import Path
import unittest
suite = unittest.defaultTestLoader.discover(".")
if Path("weekday.py").exists():
    assert suite.countTestCases() > 0, "The implementation needs executable tests"
assert unittest.TextTestRunner().run(suite).wasSuccessful()
"""

CHECK = """from pathlib import Path
from subprocess import check_output
import sys
assert Path('README.md').read_text().strip() == 'baseline'
if Path('weekday.py').exists():
    from weekday import is_weekend
    assert [is_weekend(d) for d in range(1, 8)] == [False] * 5 + [True] * 2
    for day in (-1, 0, 8):
        try:
            is_weekend(day)
        except ValueError:
            continue
        raise AssertionError('out-of-range day')
if Path('report.py').exists():
    for d in range(1, 8):
        assert check_output([sys.executable, 'report.py', str(d)]).strip() == (
            b'weekend' if d >= 6 else b'weekday'
        )
"""


def test_single_approval_stages_verified_steps_on_real_gitea(client, settings, repository):
    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("Run the paid exercise once")
    original = resolve(repository, "HEAD")
    project = (
        client.post(
            "/api/projects",
            json=dict(
                name="Private integration",
                require_pr=True,
                repository=str(repository),
                checks=[["python3", "-B", "-c", CHECK], ["python3", "-B", "-c", SUITE]],
            ),
        )
        .raise_for_status()
        .json()
    )
    peer = reviewer(client, project)
    root = base(project)
    with service(
        client,
        project,
        settings,
        runtime="codex",
        workflow="integrated",
        model="gpt-6.2-sol",
        timeout=300,
        duration=1800,
        workers=1,
    ) as (runner, run):
        deadline = time.monotonic() + 1700
        plan = (
            client.post(
                root + "/plans", json=dict(run_id=run["id"], goal=GOAL, idempotency_key="real-gitea-plan")
            )
            .raise_for_status()
            .json()
        )
        uri = root + "/plans/" + plan["id"]

        def view():
            return client.get(uri).raise_for_status().json()

        def ready():
            current = view()
            assert current["items"][0]["status"] not in ("failed", "cancelled", "question", "blocked")
            return current["state"] == "review"

        wait_for(runner, ready, deadline)
        proposal = view()
        assert len(proposal["steps"]) == 2 and proposal["steps"][1]["depends_on"] == [1]
        approval = {k: proposal[k] for k in ("proposal_id", "summary", "steps")}
        client.post(uri + "/approve", json=approval).raise_for_status()

        def staged():
            current = view()
            assert not current.get("blocked_reason")
            assert all(
                item["status"] not in ("failed", "cancelled", "question", "blocked")
                for item in current["items"][1:]
            )
            return current["items"][-1]["status"] == "review"

        wait_for(runner, staged, deadline)
        _, first, last = view()["items"]
        assert first["status"] == "staged"
        final = detail(peer, project, {"id": last["attempt_id"]})
        sha = final["head_sha"]
        assert final["agent_role"] == "tester" and final["flow"]["verdict"] == "pass"
        with runner.sessions() as db:
            server = db.get(Run, run["id"])
            mirror = mirror_path(settings, db.get(Project, project["id"]))
            assert resolve(mirror, "main") == original
            sessions = set()
            for item in (first, last):
                qa = db.get(Attempt, item["attempt_id"])
                author = db.get(Attempt, qa.flow["source_id"])
                assert qa.native_session and author.native_session and qa.head_sha == author.head_sha
                sessions.update((author.native_session, qa.native_session))
                assert db.get(Delivery, author.id).state == "tested" and author.status == "tested"
                assert all(c["source"] == "docker" and c["exit_code"] == 0 for c in qa.checks)
                assert db.get(Task, qa.task_id).accepted_attempt_id is None
            assert len(sessions) == 4
            assert list(db.scalars(select(Delivery.pull).where(Delivery.pull.is_not(None)))) == [
                final["delivery"]["pull"]
            ]
            assert "is_weekend" in git(mirror, "show", sha + ":weekday.py")
            assert "is_weekend" in git(mirror, "show", sha + ":report.py")
            assert git(mirror, "ls-tree", "-r", "--name-only", sha).count("test") >= 1
        assert request(client, project, final, sha).status_code == 409
        assert request(peer, project, final, sha).status_code == 202
        wait_for(runner, lambda: view()["state"] == "completed", deadline)
        assert all(step["status"] == "done" for step in view()["items"][1:])
        with stack.connect(settings, server) as repo:
            assert repo.head("main") == sha == resolve(mirror, "main")
            assert repo.get("/pulls/" + str(final["delivery"]["pull"]))["merged"] is True
        assert resolve(repository, "HEAD") == original and not (repository / "report.py").exists()
        print("Plan", plan["id"], "Gitea PR", final["delivery"]["pull"], "merged", sha)


def test_gitea_failed_base_stops_before_metered_agent(client, project, settings):
    from conftest import task
    from test_runs import dispatch_run

    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("Run once on disposable SQLite")
    client.put(
        base(project) + "/checks", json={"checks": [["python3", "-c", "raise SystemExit(1)"]]}
    ).raise_for_status()
    with service(
        client,
        project,
        settings,
        runtime="codex",
        workflow="verified",
        model="gpt-6.2-sol",
        timeout=150,
        duration=420,
    ) as (runner, run):
        first = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
        wait_for(runner, lambda: detail(client, project, first)["status"] == "failed", time.monotonic() + 320)
        row = detail(client, project, first)
        assert row["error"].startswith("baseline:") and "base" in row["error"]
        assert not row["native_session"] and not row["delivery"] and not row["head_sha"]
        assert not (settings.data / "attempts" / first["id"] / "agent.log").exists()


def test_gitea_revision_reuses_verified_code_and_closes_old_pull(client, project, settings, repository):
    from conftest import task
    from test_runs import dispatch_run

    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("Run once on disposable SQLite")
    peer = reviewer(client, project)
    original = resolve(repository, "HEAD")
    with service(
        client,
        project,
        settings,
        runtime="codex",
        workflow="verified",
        model="gpt-6.2-sol",
        timeout=240,
        duration=1600,
    ) as (runner, run):
        parent = task(
            client,
            project,
            title="Add a plain text release note",
            description="Create RELEASE.txt with a single line containing Ready. Keep README.md unchanged.",
            criteria="RELEASE.txt contains Ready. Any later review notes may add further lines.",
        )
        dispatch_run(client, project, run, parent).raise_for_status()
        uri = base(project) + "/attempts"

        def current():
            return client.get(uri, params=dict(run_id=run["id"])).raise_for_status().json()[0]

        def ready():
            attempt = current()
            assert attempt["status"] not in ("cancelled", "blocked", "question", "failed")
            return attempt["status"] == "review"

        deadline = time.monotonic() + 1400
        wait_for(runner, ready, deadline)
        first = detail(peer, project, current())
        assert first["flow"]["kind"] == "qa"
        result = (
            peer.post(
                uri + "/" + first["id"] + "/reject",
                json=dict(
                    reason="Keep Ready as the first line. Append Reviewed as a second line in RELEASE.txt.",
                    head_sha=first["head_sha"],
                    revision=True,
                ),
            )
            .raise_for_status()
            .json()
        )
        assert result["flow"]["kind"] == "revision" and result["flow"]["head_sha"] == first["head_sha"]
        wait_for(runner, ready, deadline)
        final = detail(client, project, current())
        assert first["id"] != final["id"] and final["flow"]["verdict"] == "pass"
        with runner.sessions() as db:
            server = db.get(Run, run["id"])
            mirror = mirror_path(settings, db.get(Project, project["id"]))
            assert git(mirror, "show", final["head_sha"] + ":RELEASE.txt").splitlines() == [
                "Ready",
                "Reviewed",
            ]
            assert git(mirror, "merge-base", first["head_sha"], final["head_sha"]) == first["head_sha"]
        with stack.connect(settings, server) as repo:
            previous = repo.get("/pulls/" + str(first["delivery"]["pull"]))
            assert previous["state"] == "closed" and previous["merged"] is False
            assert repo.get("/pulls/" + str(final["delivery"]["pull"]))["state"] == "open"
            assert repo.head("main") == resolve(mirror, "main") == original
        assert request(peer, project, final, final["head_sha"]).status_code == 409
        assert final["delivery"]["can_approve"]
        assert request(client, project, final, final["head_sha"]).status_code == 202
        wait_for(runner, lambda: detail(client, project, final)["status"] == "accepted", deadline)
        assert resolve(repository, "HEAD") == original
        assert not (repository / "RELEASE.txt").exists()
        print(
            "Revised Gitea PR",
            first["delivery"]["pull"],
            "to PR",
            final["delivery"]["pull"],
            "merged",
            final["head_sha"],
        )
