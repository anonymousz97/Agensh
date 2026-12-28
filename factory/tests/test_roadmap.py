"""Interactions between scoped feedback, resume, quota, product review and verified lessons."""

from pathlib import Path

from conftest import task
from test_affected_ci import PLANNER, SKILLS, write
from test_checkpoints import interrupt_before, payload
from test_delivery import base
from test_github_workflows import agent as agent
from test_github_workflows import step
from test_integration import detail
from test_learning import decide, propose, verified
from test_product_acceptance import assessment, decision
from test_quota import balance
from test_routing import confirm, preview, publish, ready, save
from test_verification import worker as worker

from agensh_factory.affected_ci import MARKERS
from agensh_factory.gitops import git, resolve
from agensh_factory.models import QuotaClaim


def test_early_receipt_survives_interruption_but_never_replaces_ci_or_signoff(
    client, repository, agent, monkeypatch
):
    for name in MARKERS:
        write(repository, name, "")
    write(repository, ".gitignore", "__pycache__/\n")
    smoke = (
        "from pathlib import Path\nimport unittest\nclass Check(unittest.TestCase):\n"
        "    def test_cli(self): self.assertIn('public change', Path('skills/infra/cli.py').read_text())\n"
    )
    write(repository, "core/scripts/test_affected_checks.py", smoke)
    write(repository, "skills/tests/test_smoke.py", smoke)
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "Fixture with Agensh components")
    before = resolve(repository, "HEAD")
    project = (
        client.post(
            "/api/projects",
            json=dict(
                name="Agensh",
                repository=str(repository),
                checks=[PLANNER, SKILLS],
                affected_ci=True,
                require_product_acceptance=True,
            ),
        )
        .raise_for_status()
        .json()
    )
    root = base(project) + "/attempts/"
    binary = Path(agent.settings.codex_binary)
    binary.write_text(binary.read_text().replace("Path(key+'.txt')", "Path('skills/infra/cli.py')"))
    publish(client)
    run = ready(client, project, "codex")
    pool = save(client, project, run)
    item = task(client, project, agent=dict(kind="feature"), criteria="Keep the CLI\nShow the report")
    route = preview(client, project, item, pool)
    assert route["selected"] == run["id"]
    queued = confirm(client, project, item, route).raise_for_status().json()
    interrupt_before(agent, monkeypatch, "check-0")
    source = detail(client, project, queued)
    assert source["status"] == "failed", source["error"]
    assert source["checkpoint"]["completed"] == [{"index": 1, "exit_code": 0}]
    assert source["affected_ci"]["results"] == [{"number": 2, "exit_code": 0}]
    assert source["routing"]["selected"] == run["id"] and source["checks"] == []
    first = balance(client, project)
    assert first["used"] == 14 and first["reserved"] == 0

    url = root + source["id"] + "/resume-checkpoint"
    child = client.post(url, json=payload(source)).raise_for_status().json()
    assert client.post(url, json=payload(source)).raise_for_status().json()["id"] == child["id"]
    step(agent)
    row = detail(client, project, child)
    assert row["status"] == "review", row["error"]
    assert row["head_sha"] == source["checkpoint"]["head_sha"]
    assert [c["command"] for c in row["checks"]] == [PLANNER, SKILLS]
    assert not row["native_session"] and not row["lesson_ids"]
    assert balance(client, project)["used"] == 14
    with agent.sessions() as db:
        assert not db.get(QuotaClaim, child["id"])
    review = root + row["id"]
    assert propose(client, project, row).status_code == 409
    assert client.post(review + "/accept", json=decision(row)).status_code == 409
    client.put(review + "/product-acceptance", json=assessment(row)).raise_for_status()
    client.post(review + "/accept", json=decision(row, 1)).raise_for_status()
    draft = propose(client, project, row).raise_for_status().json()
    assert decide(client, project, draft).raise_for_status().json()["eligible"]
    assert resolve(repository, "HEAD") == before and not git(repository, "status", "--porcelain")


def test_retiring_lesson_at_pooled_launch_releases_hold_without_measuring_zero(
    client, project, agent, monkeypatch
):
    lesson = verified(client, project, agent)
    publish(client)
    run = ready(client, project, "codex")
    pool = save(client, project, run)
    item = task(client, project, agent=dict(kind="feature"))
    row = confirm(client, project, item, preview(client, project, item, pool)).raise_for_status().json()
    original = agent.process

    def retire(*args, **kwargs):
        if args[3] == "agent":
            assert kwargs["lessons"][0]["id"] == lesson["id"]
            decide(client, project, lesson, "retire").raise_for_status()
        return original(*args, **kwargs)

    monkeypatch.setattr(agent, "process", retire)
    step(agent)
    current = detail(client, project, row)
    assert current["status"] == "failed" and "lessons" in current["error"]
    with agent.sessions() as db:
        assert db.get(QuotaClaim, row["id"]).launched_at is None
    state = balance(client, project)
    assert not state["used"] and not state["reserved"] and not state["unconfirmed"]
    assert not current["lesson_ids"] and not current["native_session"]


def test_stale_browser_cannot_overwrite_a_new_check_policy(client, project):
    path = base(project) + "/checks"
    old = project.get("checks_revision")
    assert old
    first = dict(previous_revision=old, checks=project["checks"], affected_ci=True)
    current = client.put(path, json=first).raise_for_status().json()
    assert current["affected_ci"] and current["checks_revision"] != old
    conflict = dict(
        previous_revision=old, checks=[["true"]], require_product_acceptance=True, affected_ci=False
    )
    assert client.put(path, json=conflict).status_code == 409
    kept = client.get(base(project)).raise_for_status().json()
    assert (
        kept["checks"] == project["checks"] and not kept["require_product_acceptance"] and kept["affected_ci"]
    )
    # Clients predating policy snapshots still preserve all omitted flags.
    client.put(path, json=dict(checks=kept["checks"], require_product_acceptance=True)).raise_for_status()
    assert client.put(path, json={**first, "previous_revision": kept["checks_revision"]}).status_code == 409
