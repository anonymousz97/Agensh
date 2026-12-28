"""Product sign-off is distinct from CI, a Tester verdict and final delivery."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import dispatch, task
from sqlalchemy import select
from test_auth import member
from test_delivery import base, change, execute, service, sync
from test_github_delivery import candidate, refresh
from test_github_delivery import host as host
from test_integrated_plan import integrated, step
from test_integration import detail, reviewer
from test_runs import create_run
from test_verification import worker as worker

from agensh_factory.models import Event, Task


def enable(client, project, enabled=True):
    res = client.put(
        base(project) + "/checks",
        json=dict(checks=project["checks"], require_product_acceptance=enabled),
    )
    assert res.status_code == 200, res.text
    assert res.json()["require_product_acceptance"] is enabled


def prepared(client, project, worker):
    enable(client, project)
    item = task(client, project, criteria="1. Keep search filters\n\n- Show zero results")
    queued = dispatch(client, project, item).raise_for_status().json()
    execute(worker)
    row = detail(client, project, queued)
    assert row["status"] == "review", row.get("error")
    return base(project) + "/attempts/" + row["id"], row


def assessment(row, **changes):
    view = row["product_acceptance"]
    data = dict(
        version=view["version"],
        head_sha=row["head_sha"],
        revision=view["revision"],
        entries=[
            dict(id=c["id"], status="pass", note=f"Checked example {n} manually", check_index=0)
            for n, c in enumerate(view["criteria"])
        ],
    )
    return {**data, **changes}


def decision(row, version=None):
    return dict(head_sha=row["head_sha"], reason="Inspected the entire change", product_version=version)


def test_owner_evaluates_each_criterion_then_accepts_the_exact_version(client, project, worker):
    url, row = prepared(client, project, worker)
    view = row["product_acceptance"]
    assert [c["text"] for c in view["criteria"]] == ["Keep search filters", "Show zero results"]
    assert view["editable"] and not view["ready"] and view["passed"] == 0
    assert client.post(url + "/accept", json=decision(row)).status_code == 409
    path = url + "/product-acceptance"
    payload = assessment(row)
    for changes in (
        dict(head_sha="b" * 40),
        dict(revision="a" * 64),
        dict(entries=payload["entries"][:1]),
        dict(entries=payload["entries"][:1] * 2),
    ):
        assert client.put(path, json={**payload, **changes}).status_code == 409
    for update in (
        dict(note=" "),
        dict(note="secret=private-value"),
        dict(check_index=True),
        dict(status="ok"),
    ):
        invalid = assessment(row)
        invalid["entries"][0].update(update)
        response = client.put(path, json=invalid)
        assert response.status_code == 422 and "private-value" not in response.text
    payload["entries"][0]["check_index"] = 1
    assert client.put(path, json=payload).status_code == 409
    payload = assessment(row)
    payload["entries"][1].update(status="fail", note="Empty state missing", check_index=None)
    for _ in range(2):
        review = client.put(path, json=payload).raise_for_status().json()
        assert review["passed"] == 1 and review["version"] == 1 and not review["ready"]
    assert client.post(url + "/accept", json=decision(row, 1)).status_code == 409
    assert client.get(base(project) + "/progress").json()["accepted"] == 0
    assert client.put(path, json=assessment(row)).status_code == 409
    report = client.put(path, json=assessment(row, version=1)).raise_for_status().json()
    assert report["ready"] and report["version"] == 2 and report["passed"] == 2
    for stale in (None, 1):
        assert client.post(url + "/accept", json=decision(row, stale)).status_code == 409
    result = client.post(url + "/accept", json=decision(row, 2)).raise_for_status().json()
    assert result["status"] == "accepted" and result["review"]["product"]["passed"] == 2
    assert client.put(path, json=assessment(row, version=2)).status_code == 409
    assert not client.get(url).json()["product_acceptance"]["editable"]
    assert client.get(base(project) + "/progress").json()["accepted"] == 1
    with worker.sessions() as db:
        events = list(db.scalars(select(Event).where(Event.kind == "product.evaluated")))
        assert len(events) == 2 and all("Checked example" not in str(e.detail) for e in events)


def test_product_scoping_private_notes_and_drift(client, project, repository, worker):
    url, row = prepared(client, project, worker)
    peer = member(client)
    grant = base(project) + "/members/alice"
    path = url + "/product-acceptance"
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    assert (
        client.put(
            base(other) + "/attempts/" + row["id"] + "/product-acceptance", json=assessment(row)
        ).status_code
        == 409
    )
    assert peer.get(url).status_code == 403
    assert client.put(path, json=assessment(row)).status_code == 200
    for role in ("operator", "viewer"):
        client.put(grant, json={"role": role}).raise_for_status()
        assert peer.put(path, json=assessment(row)).status_code == 403
        info = peer.get(url).raise_for_status().json()
        assert info["product_acceptance"]["passed"] == 2 and not info["product_acceptance"]["editable"]
        assert "Checked example" not in str(info)
        assert "Checked example" not in peer.get(base(project) + "/events").text
    assert "Checked example" not in client.get(base(project) + "/attempts").text
    assert (
        client.put(
            base(project) + "/checks", json=dict(checks=project["checks"], require_product_acceptance=False)
        ).status_code
        == 409
    )
    with worker.sessions.begin() as db:
        db.get(Task, row["task_id"]).criteria = "Unexpected new requirement"
    info = client.get(url).json()["product_acceptance"]
    assert info["stale"] and not info["ready"] and info["passed"] == 0
    assert client.post(url + "/accept", json=decision(row, 1)).status_code == 409


def test_compare_and_swap_serializes_competing_assessments(client, project, worker):
    url, row = prepared(client, project, worker)

    def send(note):
        change = assessment(row)
        change["entries"][0]["note"] = note
        return client.put(url + "/product-acceptance", json=change).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(send, ("Example one", "Example two"))) == [200, 409]
    assert client.get(url).json()["product_acceptance"]["version"] == 1


def test_project_policy_applies_to_new_runs_only(client, project):
    run = create_run(client, project)
    assert not run["require_product_acceptance"]
    enable(client, project)
    next_run = create_run(client, project)
    assert next_run["require_product_acceptance"]
    enable(client, project, False)
    records = client.get(base(project) + "/runs").json()
    assert {r["id"]: r["require_product_acceptance"] for r in records} == {
        run["id"]: False,
        next_run["id"]: True,
    }


def test_integrated_review_includes_every_staged_criterion(client, project, worker):
    enable(client, project)
    _, plan = integrated(client, project, worker)
    first, _ = step(worker, 1)
    second, _ = step(worker, 2, first)
    last, _ = step(worker, 3, second)
    url = base(project) + "/attempts/" + last
    row = client.get(url).json()
    data = row["product_acceptance"]
    assert {c["step"] for c in data["criteria"]} == {1, 2, 3}
    payload = assessment(row)
    payload["entries"][0].update(status="pending", note="", check_index=None)
    client.put(url + "/product-acceptance", json=payload).raise_for_status()
    assert client.post(url + "/accept", json=decision(row, 1)).status_code == 409
    assert client.get(plan).json()["state"] == "running"
    client.put(url + "/product-acceptance", json=assessment(row, version=1)).raise_for_status()
    client.post(url + "/accept", json=decision(row, 2)).raise_for_status()
    assert client.get(plan).json()["state"] == "completed"
    assert client.get(url).json()["product_acceptance"]["passed"] == len(data["criteria"])


def test_github_product_signoff_cannot_replace_independent_review(client, project, repository, worker, host):
    enable(client, project)
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker, protected=True)
    url = base(project) + "/attempts/" + row["id"]
    save = url + "/product-acceptance"
    approve = url + "/accept"
    info = assessment(row)
    assert client.put(save, json=info).status_code == 409
    assert peer.post(approve, json={**decision(row), "confirm_protected": True}).status_code == 409
    assert not host.pushes
    assert peer.put(save, json=info).json()["ready"]
    assert peer.post(approve, json=decision(row, 1)).status_code == 409
    body = {**decision(row, 1), "confirm_protected": True}
    assert peer.post(approve, json=body).status_code == 202
    assert peer.put(save, json=assessment(row, version=1)).status_code == 409
    worker.tick()
    host.merge()
    assert refresh(peer, project, worker, row)["status"] == "review"
    host.green()
    accepted = refresh(peer, project, worker, row)
    assert accepted["status"] == "accepted" and accepted["review"]["product"]["version"] == 1
    pins = dict(base_sha=row["base_sha"], head_sha=row["head_sha"])
    manifest = peer.get(url + "/artifact", params=pins).raise_for_status().json()
    assert manifest["product"]["version"] == 1


def test_history_keeps_original_commands_after_project_policy_change(client, project, worker):
    url, row = prepared(client, project, worker)
    client.put(url + "/product-acceptance", json=assessment(row)).raise_for_status()
    client.post(url + "/accept", json=decision(row, 1)).raise_for_status()
    client.put(
        base(project) + "/checks", json={"checks": [["python3", "-V"]], "require_product_acceptance": False}
    ).raise_for_status()
    data = client.get(url).json()["product_acceptance"]
    assert data["ready"] and not data["stale"] and data["passed"] == 2
    pins = dict(base_sha=row["base_sha"], head_sha=row["head_sha"])
    manifest = client.get(url + "/artifact", params=pins).raise_for_status().json()
    assert manifest["product"] == {"version": 1, "passed": 2}


def test_revoked_product_evidence_prevents_github_publication(client, project, repository, worker, host):
    from agensh_factory.models import ProductReview

    enable(client, project)
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    url = base(project) + "/attempts/" + row["id"]
    peer.put(url + "/product-acceptance", json=assessment(row)).raise_for_status()
    peer.post(url + "/accept", json=decision(row, 1)).raise_for_status()
    with worker.sessions.begin() as db:
        report = db.get(ProductReview, (row["id"], 1))
        report.entries = [{**e, "check_index": 15} for e in report.entries]
    worker.tick()
    assert not host.pushes
    assert "Product" in client.get(url).json()["delivery"]["error"]


@pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="needs Docker")
def test_product_evidence_survives_gitea_integration(client, project, settings, repository):
    enable(client, project)
    peer = reviewer(client, project)
    with service(client, project, settings) as (runner, run):
        change(repository, "Review product behavior")
        item = sync(client, project, run)
        execute(runner)
        row = detail(peer, project, item)
        url = base(project) + "/attempts/" + row["id"]
        assert peer.post(url + "/accept", json=decision(row)).status_code == 409
        assert peer.put(url + "/product-acceptance", json=assessment(row)).json()["ready"]
        for _ in range(2):
            assert peer.post(url + "/accept", json=decision(row, 1)).status_code == 202
        # The worker learns the original reviewer lost authority before sending a merge.
        client.delete(base(project) + "/members/alice").raise_for_status()
        runner.tick()
        other = member(client, "bob")
        client.put(base(project) + "/members/bob", json={"role": "owner"}).raise_for_status()
        retry = detail(other, project, item)
        assert retry["status"] == "review" and retry["product_acceptance"]["editable"]
        assert not retry["product_acceptance"]["ready"]
        assert other.post(url + "/accept", json=decision(row, 1)).status_code == 409
        assert other.put(url + "/product-acceptance", json=assessment(retry)).json()["ready"]
        assert other.post(url + "/accept", json=decision(row, 2)).status_code == 202
        runner.tick()
        observed = detail(other, project, item)
        assert observed["status"] == "accepted" and observed["review"]["product"]["version"] == 2
        assert observed["review"]["actor"] == "bob"
        assert observed["product_acceptance"]["ready"]
        assert observed["delivery"]["receipt"]["merge_sha"] == row["head_sha"]
        pins = dict(base_sha=row["base_sha"], head_sha=row["head_sha"])
        manifest = other.get(url + "/artifact", params=pins).raise_for_status().json()
        assert manifest["product"]["version"] == 2
