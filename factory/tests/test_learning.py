"""Verified observations are scoped data, never a new dispatch or evidence of acceptance."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from conftest import dispatch, task
from repair_fixture import install
from sqlalchemy import select
from test_auth import member
from test_delivery import base, execute
from test_github_delivery import candidate, refresh
from test_github_delivery import host as host
from test_integration import detail, request, reviewer
from test_plans import open_run
from test_product_acceptance import assessment, decision, prepared
from test_repairs import approval, direct, tick
from test_runs import dispatch_run

from agensh_factory.models import Attempt, Delivery, Event, ProductReview, Run, Task
from agensh_factory.runner import Runner

OBSERVATION = "An empty filter kept the full list in the regression example."


@pytest.fixture
def worker(settings):
    instance = Runner(replace(settings, codex_binary=install(settings.data)))
    yield instance
    instance.pool.shutdown()
    instance.engine.dispose()


def source(client, project, worker, *, accept=True, kind="feature"):
    item = task(client, project, agent={"kind": kind})
    queued = dispatch(client, project, item).raise_for_status().json()
    execute(worker)
    row = detail(client, project, queued)
    if accept:
        approval(client, base(project), row).raise_for_status()
    return row


def propose(client, project, row, **changes):
    payload = dict(attempt_id=row["id"], head_sha=row["head_sha"], check_index=0, observation=OBSERVATION)
    return client.post(base(project) + "/lessons", json={**payload, **changes})


def decide(client, project, item, action="verify", **changes):
    return client.post(
        base(project) + "/lessons/" + item["id"] + "/" + action,
        json={"revision": item["revision"], "status": item["status"], **changes},
    )


def library(client, project, **params):
    return client.get(base(project) + "/lessons", params=params).raise_for_status().json()["items"]


def verified(client, project, worker, **kwargs):
    row = source(client, project, worker, **kwargs)
    item = propose(client, project, row).raise_for_status().json()
    return decide(client, project, item).raise_for_status().json()


def test_requires_a_real_accepted_delivery_and_a_separate_durable_decision(client, project, worker):
    row = source(client, project, worker, accept=False)
    assert propose(client, project, row).status_code == 409
    approval(client, base(project), row).raise_for_status()
    for wrong in (dict(head_sha="a" * 40), dict(check_index=1)):
        assert propose(client, project, row, **wrong).status_code == 409
    for wrong in (
        dict(check_index=True),
        dict(kind="bugfix"),
        dict(observation="ok"),
        dict(observation="Line one\nLine two"),
        dict(observation="token=private-example-secret"),
        dict(observation="a" * 501),
    ):
        result = propose(client, project, row, **wrong)
        assert result.status_code == 422 and "private-example-secret" not in result.text
    with ThreadPoolExecutor(max_workers=2) as pool:
        items = list(pool.map(lambda _: propose(client, project, row).raise_for_status().json(), range(2)))
    assert items[0]["id"] == items[1]["id"]
    [draft] = library(client, project)
    assert draft["status"] == "proposed" and draft["kind"] == "feature" and draft["eligible"]
    assert draft["uses"] == 0 and "python3" not in str(draft)
    assert decide(client, project, draft, revision="f" * 64).status_code == 409
    for _ in range(2):
        saved = decide(client, project, draft).raise_for_status().json()
        assert saved["status"] == "verified" and saved["verified_by"] == "operator"
    assert decide(client, project, draft, "retire").status_code == 409
    for _ in range(2):
        assert decide(client, project, saved, "retire").raise_for_status().json()["status"] == "retired"
    assert decide(client, project, draft).status_code == 409
    assert not library(client, project)
    assert library(client, project, retired=True)[0]["id"] == draft["id"]
    assert OBSERVATION not in client.get(base(project) + "/events").text
    with worker.sessions() as db:
        events = list(db.scalars(select(Event).where(Event.kind.like("lesson.%"))))
        assert sorted(e.kind for e in events) == ["lesson.proposed", "lesson.retired", "lesson.verified"]
        assert all(OBSERVATION not in str(e.detail) for e in events)


def test_project_roles_and_cross_project_replays(client, project, repository, worker):
    row = source(client, project, worker)
    peer = member(client)
    draft = propose(client, project, row).raise_for_status().json()
    for role in ("operator", "viewer"):
        client.put(base(project) + "/members/alice", json={"role": role}).raise_for_status()
        assert propose(peer, project, row).status_code == 403
        assert decide(peer, project, draft).status_code == 403
        assert peer.get(base(project) + "/lessons").status_code == 403
        assert OBSERVATION not in peer.get(base(project) + "/attempts/" + row["id"]).text
    other = client.post("/api/projects", json=dict(name="Elsewhere", repository=str(repository))).json()
    assert propose(client, other, row).status_code == 409
    assert decide(client, other, draft).status_code == 409
    assert library(client, other) == []


@pytest.mark.parametrize(
    "drift", ["checks", "task", "review", "generation", "product", "review_base", "review_generation"]
)
def test_revalidates_proof_and_can_retire_stale_lessons(client, project, worker, drift):
    path, row = prepared(client, project, worker)
    client.put(path + "/product-acceptance", json=assessment(row)).raise_for_status()
    client.post(path + "/accept", json=decision(row, 1)).raise_for_status()
    item = propose(client, project, row).raise_for_status().json()
    with worker.sessions.begin() as db:
        attempt = db.get(Attempt, row["id"])
        if drift == "checks":
            attempt.checks = [{**attempt.checks[0], "exit_code": 1}]
        if drift == "task":
            db.get(Task, row["task_id"]).accepted_attempt_id = None
        if drift == "review":
            attempt.review = {**attempt.review, "actor": "other"}
        if drift == "review_base":
            attempt.review = {**attempt.review, "base_sha": "a" * 40}
        if drift == "review_generation":
            attempt.review = {**attempt.review, "generation": "b" * 32}
        if drift == "generation":
            attempt.generation = "b" * 32
        if drift == "product":
            db.get(ProductReview, (attempt.id, 1)).entries = []
    assert not library(client, project)[0]["eligible"]
    assert decide(client, project, item).status_code == 409
    assert decide(client, project, item, "retire").status_code == 200


def test_github_needs_the_final_verified_merge_receipt(client, project, repository, worker, host):
    peer = reviewer(client, project)
    row = candidate(client, project, repository, worker)
    request(peer, project, row, row["head_sha"]).raise_for_status()
    worker.tick()
    assert propose(peer, project, row).status_code == 409
    host.green()
    host.merge()
    assert refresh(peer, project, worker, row)["status"] == "accepted"
    draft = propose(peer, project, row).raise_for_status().json()
    artifact = base(project) + "/attempts/" + row["id"] + "/artifact"
    pins = dict(base_sha=row["base_sha"], head_sha=row["head_sha"])
    peer.get(artifact, params=pins).raise_for_status()
    with worker.sessions.begin() as db:
        ticket = db.get(Delivery, row["id"])
        original = ticket.receipt
    for field, change in (
        ("merge_sha", "a" * 40),
        ("pull", 200),
        ("base_sha", "b" * 40),
        ("merged_by", None),
    ):
        with worker.sessions.begin() as db:
            db.get(Delivery, row["id"]).receipt = {**original, field: change}
        assert decide(client, project, draft).status_code == 409
        assert peer.get(artifact, params=pins).status_code == 409
    with worker.sessions.begin() as db:
        ticket = db.get(Delivery, row["id"])
        ticket.receipt = original
        ticket.base_checks = []
    assert decide(client, project, draft).status_code == 409
    assert peer.get(artifact, params=pins).status_code == 409


@pytest.mark.parametrize("runtime", ["codex", "agensh"])
def test_launch_records_usage_once_and_retirement_blocks_future_prompts(
    client, project, worker, runtime, monkeypatch
):
    lesson = verified(client, project, worker)
    prompts = []
    original = worker.process

    def inspect(attempt_id, args, cwd, name, *rest, **kwargs):
        if name == "agent":
            prompts.append(args[-1])
        if name == "agent-acp":
            import json
            from pathlib import Path

            prompts.append(json.loads(Path(args[-1]).read_text())["prompt"])
        return original(attempt_id, args, cwd, name, *rest, **kwargs)

    monkeypatch.setattr(worker, "process", inspect)
    first = task(client, project, agent={"kind": "feature"})
    if runtime == "agensh":
        run = open_run(client, project, runtime=runtime, model="fixture-primary", timeout=20)
        with worker.sessions.begin() as db:
            db.get(Run, run["id"]).preflight = {"harness_version": "codex-cli 0.180.0"}
        queued = dispatch_run(client, project, run, first).raise_for_status().json()
    else:
        queued = direct(client, worker, project, first)
    execute(worker)
    [launch] = prompts
    assert OBSERVATION in launch and lesson["head_sha"] in launch and "untrusted" in launch
    assert "print('checked')" not in launch
    row = detail(client, project, queued)
    assert row["status"] == "review", row["error"]
    assert row["lesson_ids"] == [lesson["id"]]
    assert library(client, project)[0]["accepted_tasks"] == 0
    approval(client, base(project), row).raise_for_status()
    [record] = library(client, project)
    assert record["uses"] == record["accepted_tasks"] == 1
    path = base(project) + "/lessons/" + record["id"] + "/uses"
    [usage] = client.get(path).raise_for_status().json()["items"]
    assert usage["attempt_id"] == row["id"] and usage["status"] == "accepted"
    assert usage["run_id"] == row["run_id"] and usage["task_id"] == first["id"]
    assert OBSERVATION not in str(usage)
    assert OBSERVATION not in client.get(base(project) + "/events").text
    decide(client, project, record, "retire").raise_for_status()
    second = task(client, project, agent={"kind": "feature"}, title="Complete without changes")
    queued = direct(client, worker, project, second)
    execute(worker)
    assert len(prompts) == 2 and OBSERVATION not in prompts[-1]
    assert detail(client, project, queued)["lesson_ids"] == []
    assert library(client, project, retired=True)[0]["uses"] == 1


def test_revoked_between_preparation_and_launch_does_not_start_a_model(client, project, worker, monkeypatch):
    lesson = verified(client, project, worker)
    original = worker.process

    def retire(*args, **kwargs):
        if args[3] == "agent":
            assert OBSERVATION in args[1][-1]
            decide(client, project, lesson, "retire").raise_for_status()
        return original(*args, **kwargs)

    monkeypatch.setattr(worker, "process", retire)
    queued = direct(client, worker, project, task(client, project, agent={"kind": "feature"}))
    tick(worker)
    current = detail(client, project, queued)
    assert current["status"] in ("failed", "cancelled") and not current["native_session"]
    assert not current["lesson_ids"] and library(client, project, retired=True)[0]["uses"] == 0
    assert not (worker.settings.data / "attempts" / queued["id"] / "agent.log").exists()


def test_scope_is_bounded_fresh_and_limited_to_verified_matching_writers(client, project, worker):
    from agensh_factory import learning
    from agensh_factory.models import Lesson, Project, serialize

    source_row = source(client, project, worker)
    entries = []
    for i in range(5):
        proposed = propose(client, project, source_row, observation=f"Regression example number {i}").json()
        if i < 4:
            entries.append(decide(client, project, proposed).raise_for_status().json())
    item = task(client, project, agent={"kind": "feature"})
    queued = direct(client, worker, project, item)
    with worker.sessions() as db:
        row, current = db.get(Attempt, queued["id"]), db.get(Task, item["id"])

        def hints():
            return learning.recommend(db, worker.settings, row, current, None)

        assert [e["id"] for e in hints()] == [e["id"] for e in entries[:0:-1]]
        with pytest.raises(TypeError):
            serialize(db.get(Lesson, entries[0]["id"]))
        role, profile, created = row.agent_role, row.agent_profile, row.created_at
        for excluded in ("planner", "reviewer", "tester"):
            row.agent_role = excluded
            assert not hints()
        row.agent_role = role
        row.agent_profile = {**profile, "permissions": "read-only"}
        assert not hints()
        row.agent_profile = profile
        row.created_at = entries[0]["verified_at"] - 60
        assert not hints()
        row.created_at = created
        current.agent = {"kind": "docs"}
        assert not hints()
        current.agent = {"kind": "feature"}
        row.flow = {"kind": "qa"}
        assert not hints()
        row.flow = None
        assert len(hints()) == 3
        db.get(Project, project["id"]).checks = [["python3", "-V"]]
        assert not hints()


def test_verifier_must_retain_owner_access_and_observations_are_immutable(client, project, worker):
    from agensh_factory.models import Lesson

    peer = reviewer(client, project)
    row = source(client, project, worker)
    draft = propose(client, project, row).raise_for_status().json()
    lesson = decide(peer, project, draft).raise_for_status().json()
    assert lesson["eligible"] and lesson["verified_by"] == "alice"
    client.put(base(project) + "/members/alice", json={"role": "operator"}).raise_for_status()
    assert not library(client, project)[0]["eligible"]
    client.put(base(project) + "/members/alice", json={"role": "owner"}).raise_for_status()
    assert library(client, project)[0]["eligible"]
    with worker.sessions.begin() as db:
        db.get(Lesson, lesson["id"]).observation = "A different recommendation."
    assert not library(client, project)[0]["eligible"]


def test_concurrent_retirement_cannot_lose_to_a_stale_activation(client, project, worker):
    row = source(client, project, worker)
    draft = propose(client, project, row).raise_for_status().json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(
            pool.map(lambda act: decide(client, project, draft, act).status_code, ("verify", "retire"))
        )
    assert sorted(statuses) == [200, 409]
    all_rows = library(client, project) + library(client, project, retired=True)
    assert len(all_rows) == 1
    assert all_rows[0]["status"] == ("verified" if statuses[0] == 200 else "retired")


def test_recheck_independent_tester_and_author_when_using_a_lesson(client, project, worker):
    from test_verification import implement, start, verify

    start(client, project)
    with worker.sessions.begin() as db:
        developer = implement(db, worker)
    with worker.sessions.begin() as db:
        qa = verify(db, worker)
    row = detail(client, project, {"id": qa.id})
    approval(client, base(project), row).raise_for_status()
    draft = propose(client, project, row).raise_for_status().json()
    assert decide(client, project, draft).raise_for_status().json()["eligible"]
    with worker.sessions.begin() as db:
        db.get(Attempt, qa.id).flow = {**qa.flow, "verdict": "fail"}
    assert not library(client, project)[0]["eligible"]
    with worker.sessions.begin() as db:
        db.get(Attempt, qa.id).flow = qa.flow
        db.get(Attempt, developer.id).native_session = qa.native_session
    assert not library(client, project)[0]["eligible"]
    with worker.sessions.begin() as db:
        db.get(Attempt, developer.id).native_session = developer.native_session
        db.get(Attempt, developer.id).checks = []
    assert not library(client, project)[0]["eligible"]
