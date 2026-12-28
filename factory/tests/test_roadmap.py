"""Interactions between scoped feedback, resume, quota, product review and verified lessons."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from conftest import task
from sqlalchemy import select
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

from agensh_factory import acp_dispatch, runner
from agensh_factory.affected_ci import MARKERS
from agensh_factory.execution import CleanupUnconfirmed, Unconfirmed
from agensh_factory.gitops import git, resolve
from agensh_factory.models import Attempt, Event, ProductReview, QuotaClaim, Run
from agensh_factory.recovery import recover_attempt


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
    assert route["affected_ci"] and route["require_product_acceptance"]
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
    pins = dict(base_sha=before, head_sha=row["head_sha"])
    artifact = review + "/artifact"
    prior = client.get(artifact, params=pins).raise_for_status().json()
    assert prior["status"] == "review" and prior["download"]
    assert prior["product"] is None and prior["checks_passed"] == 2
    assert propose(client, project, row).status_code == 409
    assert client.post(review + "/accept", json=decision(row)).status_code == 409
    client.put(review + "/product-acceptance", json=assessment(row)).raise_for_status()
    client.post(review + "/accept", json=decision(row, 1)).raise_for_status()
    draft = propose(client, project, row).raise_for_status().json()
    assert decide(client, project, draft).raise_for_status().json()["eligible"]
    assert (
        client.post(artifact + "/download", json={**pins, "sha256": prior["download"]["sha256"]}).status_code
        == 409
    )
    report = client.get(artifact, params=pins).raise_for_status().json()
    [file] = report["files"]
    preview_file = client.get(artifact + "/files/" + file["id"], params=pins).raise_for_status().json()
    assert preview_file["text"] == "public change"
    digest = report["download"]["sha256"]
    bundle = client.post(artifact + "/download", json={**pins, "sha256": digest}).raise_for_status()
    assert hashlib.sha256(bundle.content).hexdigest() == digest
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        raw = archive.read("manifest.json")
        manifest = json.loads(raw)
        assert manifest["status"] == "accepted" and manifest["attempt_id"] == child["id"]
        assert manifest["product"] == {"version": 1, "passed": 2}
        assert manifest["checks_passed"] == 2
        assert b"Checked example" not in raw and b"python3" not in raw
    with agent.sessions.begin() as db:
        receipt = db.query(ProductReview).filter_by(attempt_id=child["id"]).one()
        receipt.entries = [{**e, "note": "Other evidence"} for e in receipt.entries]
    assert client.get(artifact, params=pins).status_code == 409
    assert client.post(artifact + "/download", json={**pins, "sha256": digest}).status_code == 409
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


def pooled_acp(client, project, agent):
    binary = Path(agent.settings.codex_binary)
    binary.with_suffix(".routing").touch()
    # The fixture completes the turn without reporting usage. Even with no
    # token measurement, the worker must keep a charge if it sent a grant.
    binary.write_text(binary.read_text().replace("thread/tokenUsage/updated", "fixture/usageLost"))
    run = ready(client, project, "agensh", model="fixture-primary", timeout=20)
    with agent.sessions.begin() as db:
        db.get(Run, run["id"]).preflight = {"harness_version": "codex-cli 0.180.0"}
    pool = save(client, project, run)
    agent.observe_harness()
    item = task(client, project, agent=dict(kind="feature"))
    row = confirm(client, project, item, preview(client, project, item, pool)).raise_for_status().json()
    return pool, row


@pytest.mark.parametrize(
    "evidence", ["failed", "missing", "stale", "running", "no_session_field", "cleanup_unknown", "lost_lease"]
)
def test_pool_releases_only_a_confirmed_acp_startup_failure(client, project, agent, monkeypatch, evidence):
    agent.tick(controls=False)
    pool, row = pooled_acp(client, project, agent)
    binary = Path(agent.settings.codex_binary)
    binary.write_text(binary.read_text().replace('model = params["model"]', "sys.exit(1)"))
    path = agent.settings.data / "attempts" / row["id"] / "acp" / "receipt.json"
    cleanup = runner.cleanup_group

    def inspect_exit(process):
        cleanup(process)
        result = json.loads(path.read_text())
        assert result["state"] == "failed" and result["native_session"] is None
        if evidence == "missing":
            path.unlink()
        elif evidence == "stale":
            path.write_text(json.dumps({**result, "generation": "f" * 32}))
        elif evidence == "running":
            path.write_text(json.dumps({**result, "state": "running"}))
        elif evidence == "no_session_field":
            del result["native_session"]
            path.write_text(json.dumps(result))
        elif evidence == "cleanup_unknown":
            raise CleanupUnconfirmed("Cannot verify shutdown")
        elif evidence == "lost_lease":
            with agent.sessions.begin() as db:
                db.get(Attempt, row["id"]).lease_until = 0

    monkeypatch.setattr(runner, "cleanup_group", inspect_exit)
    step(agent)
    if evidence == "lost_lease":
        agent.recover()
    current = detail(client, project, row)
    state = balance(client, project)
    with agent.sessions() as db:
        launched = db.get(QuotaClaim, row["id"]).launched_at
        events = list(db.scalars(select(Event.kind).where(Event.attempt_id == row["id"])))
    assert "attempt.granted" not in events and not current["native_session"]
    assert state["used"] is None and state["measured"] == 0
    if evidence == "failed":
        assert current["status"] == "failed", current["error"]
        assert state["available"] == pool["token_limit"]
        assert launched is None and not state["unresolved"]
    else:
        assert current["status"] == "unknown", current["error"]
        assert launched and state["reserved"] == pool["reservation_tokens"] and state["active"] == 1


@pytest.mark.parametrize(
    "handoff",
    [
        "retired",
        "cancelled",
        "cleanup_unknown",
        "partial_write",
        "lost_ack",
        "crash",
        "cancelled_after_grant",
        "granted",
    ],
)
def test_acp_quota_only_releases_a_proven_pre_grant_refusal(client, project, agent, monkeypatch, handoff):
    lesson = verified(client, project, agent)
    pool, row = pooled_acp(client, project, agent)
    started = agent.processes.add
    cleanup = runner.cleanup_group
    grant = acp_dispatch.grant
    sent = []

    def retire_after_spawn(attempt_id, generation, process):
        started(attempt_id, generation, process)
        decide(client, project, lesson, "retire").raise_for_status()

    def interrupted_cleanup(process):
        cleanup(process)
        raise CleanupUnconfirmed("Cannot verify shutdown")

    def deliver(directory, active, stream):
        if handoff == "cancelled":
            agent.stopping.set()
            return False
        if handoff == "partial_write" and active.native_session:
            stream.write(b'{"attempt_id":')
            stream.flush()
            raise Unconfirmed("Incomplete grant write")
        if not grant(directory, active, stream):
            return False
        sent.append(active.id)
        if handoff == "lost_ack":
            raise Unconfirmed("Grant written but receipt lost")
        if handoff == "crash":
            raise SystemExit(99)  # No committed audit or terminal transition.
        if handoff == "cancelled_after_grant":
            agent.stopping.set()
        return True

    if handoff in ("retired", "cleanup_unknown"):
        monkeypatch.setattr(agent.processes, "add", retire_after_spawn)
    if handoff == "cleanup_unknown":
        monkeypatch.setattr(runner, "cleanup_group", interrupted_cleanup)
    monkeypatch.setattr(acp_dispatch, "grant", deliver)
    if handoff == "crash":
        with pytest.raises(SystemExit):
            step(agent)
        agent.recover()
    else:
        step(agent)
    current = detail(client, project, row)
    state = balance(client, project)
    with agent.sessions() as db:
        launched = db.get(QuotaClaim, row["id"]).launched_at
        events = list(db.scalars(select(Event.kind).where(Event.attempt_id == row["id"])))
    assert sent == (
        [row["id"]] if handoff in ("lost_ack", "crash", "cancelled_after_grant", "granted") else []
    )
    assert state["used"] is None and state["measured"] == 0
    if handoff in ("retired", "cancelled"):
        if handoff == "retired":
            assert current["status"] == "failed" and "lessons" in current["error"]
        else:
            assert current["status"] == "cancelled"
        assert launched is None and "attempt.granted" not in events
        assert not current["lesson_ids"] and state["available"] == pool["token_limit"]
        assert state["reserved"] == state["unconfirmed"] == state["unresolved"] == 0
    elif handoff in ("cancelled_after_grant", "granted"):
        if handoff == "cancelled_after_grant":
            assert current["status"] == "cancelled"
        assert launched and events.count("attempt.granted") == 1
        assert current["lesson_ids"] == [lesson["id"]]
        assert state["unconfirmed"] == pool["reservation_tokens"] and state["unresolved"] == 1
    else:
        assert current["status"] == "unknown" and "attempt.granted" not in events
        assert launched and state["reserved"] == pool["reservation_tokens"] and state["active"] == 1
        with agent.sessions.begin() as db:
            recover_attempt(db, agent.settings, row["id"], "Verified stopped after interruption", True)
        reconciled = balance(client, project)
        assert reconciled["used"] is None and reconciled["reserved"] == 0
        assert reconciled["unconfirmed"] == pool["reservation_tokens"] and reconciled["unresolved"] == 1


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
