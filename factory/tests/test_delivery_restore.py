"""Recovery retains reviewed evidence and accounting without resuming work on a replacement host."""

from conftest import task
from fastapi.testclient import TestClient
from test_delivery import base
from test_github_workflows import agent as agent
from test_github_workflows import step
from test_integration import detail
from test_learning import decide, library, propose
from test_product_acceptance import assessment, decision
from test_quota import balance
from test_restore import new_sqlite
from test_routing import confirm, preview, publish, ready, save
from test_verification import worker as worker

from agensh_factory import backup, db, restore, restore_state
from agensh_factory.api import create_app
from agensh_factory.models import Run


def test_restore_cross_feature_evidence_and_no_implicit_start(client, project, agent, tmp_path):
    root = base(project)
    client.put(
        root + "/checks",
        json=dict(checks=project["checks"], affected_ci=True, require_product_acceptance=True),
    ).raise_for_status()
    publish(client)
    run = ready(client, project, "codex")
    pool = save(client, project, run)

    def deliver(number):
        item = task(client, project, title=f"Release {number}", agent={"kind": "feature"})
        route = preview(client, project, item, pool)
        queued = confirm(client, project, item, route, idempotency_key=f"backup-delivery-{number}")
        step(agent)
        row = detail(client, project, queued.raise_for_status().json())
        assert row["status"] == "review", row["error"]
        url = root + "/attempts/" + row["id"]
        client.put(url + "/product-acceptance", json=assessment(row)).raise_for_status()
        client.post(url + "/accept", json=decision(row, 1)).raise_for_status()
        return row

    source = deliver(1)
    draft = propose(client, project, source).raise_for_status().json()
    lesson = decide(client, project, draft).raise_for_status().json()
    child = deliver(2)
    assert child["lesson_ids"] == [lesson["id"]]
    path = root + "/attempts/" + source["id"] + "/artifact"
    pins = dict(base_sha=source["base_sha"], head_sha=source["head_sha"])
    report = client.get(path, params=pins).raise_for_status().json()
    assert report["download"] and report["product"]["version"] == 1
    assert balance(client, project)["used"] == 28
    archive = tmp_path / "archive"
    manifest = backup.backup(agent.settings, agent.sessions, archive)
    target = new_sqlite(agent.settings, tmp_path / "restored")
    engine, sessions = db.connect(target.database_url)
    try:
        restore.restore(target, sessions, archive)
        with sessions.begin() as session:
            stored = session.get(Run, run["id"])
            assert stored.affected_ci and stored.require_product_acceptance
            assert stored.quota_pool_id == pool["id"] and stored.state == "stopped"
            restore_state.release(session, target, manifest["id"], "Verified restored mirror", True, True)
        with TestClient(create_app(target), headers={"x-factory-request": "1"}) as after:
            after.post(
                "/api/login", json={"username": "operator", "password": "test-password-123"}
            ).raise_for_status()
            state = balance(after, project)
            assert state["used"] == 28 and state["reserved"] == state["unconfirmed"] == 0
            [record] = library(after, project)
            assert record["id"] == lesson["id"] and record["eligible"]
            assert record["uses"] == record["accepted_tasks"] == 1
            assert after.get(path, params=pins).raise_for_status().json() == report
            restored = detail(after, project, child)
            assert restored["routing"] == child["routing"]
            assert restored["lesson_ids"] == [lesson["id"]]
            assert restored["product_acceptance"]["ready"]
            assert after.get(root + "/progress").json()["accepted"] == 2
    finally:
        engine.dispose()
