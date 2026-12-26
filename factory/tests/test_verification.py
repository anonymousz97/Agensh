"""Runner-side verification with real Git revisions, public receipts and the regular queue."""

import json

import pytest
from conftest import task
from sqlalchemy import select
from test_plans import open_run, project_path
from test_revision import candidate
from test_runs import dispatch_run

from agensh_factory.activity import Recorder
from agensh_factory.assignment import identity, instructions
from agensh_factory.domain import Rejected
from agensh_factory.evidence import index
from agensh_factory.gitops import git, mirror_path, resolve, workspace
from agensh_factory.models import Attempt, Project, Run, Task
from agensh_factory.runner import Runner
from agensh_factory.scheduler import Admission

PASS = json.dumps(
    dict(verdict="pass", summary="Correct behavior", evidence=["Verified the Friday case in tests."])
)
FAIL = json.dumps(dict(verdict="fail", summary="Sunday still fails", evidence=["Sunday is not covered."]))


@pytest.fixture
def worker(settings):
    worker = Runner(settings)
    yield worker
    worker.pool.shutdown()
    worker.engine.dispose()


def start(client, project, workflow="verified"):
    run = open_run(client, project, workflow=workflow)
    item = task(client, project, agent={"role": "developer", "kind": "feature"})
    first = dispatch_run(client, project, run, item).raise_for_status().json()
    assert first["independent_qa"] is True
    return first


def implement(db, worker, text="first draft", filename="change.txt"):
    from agensh_factory import verification

    row = Admission(db, 2).next()
    assert row and row.agent_role != "tester" and row.agent_profile["permissions"] == "workspace-write"
    project = db.get(Project, row.project_id)
    run = db.get(Run, row.run_id) if row.run_id else None
    if (row.flow or {}).get("kind") == "qa_fix":
        assert "Sunday still fails" in instructions(worker.settings, row, db.get(Task, row.task_id))
    row.native_session = "author-" + row.id
    candidate(db, worker.settings, row, text, filename)
    verification.publish(worker, db, row, project, run)
    db.flush()
    assert row.status == "tested"
    assert db.get(Task, row.task_id).status == "assigned"
    return row


def verify(db, worker, report=PASS, *, tool=True, disable_at_report=None):
    from agensh_factory import verification

    row = Admission(db, 2).next()
    project = db.get(Project, row.project_id)
    task = db.get(Task, row.task_id)
    run = db.get(Run, row.run_id) if row.run_id else None
    assert row.agent_role == "tester" and row.agent_profile["permissions"] == "read-only"
    assert row.flow["kind"] == "qa"
    row.native_session = "tester-" + row.id
    source = db.get(Attempt, row.flow["source_id"])
    path, base, branch = workspace(worker.settings, project, row)
    row.base_sha, row.branch = base, branch
    assert resolve(path, "HEAD") == source.head_sha
    prompt = instructions(worker.settings, row, task, checkout=path, base=base)
    assert '"verdict"' in prompt and source.head_sha in prompt and source.base_sha in prompt
    if tool:
        Recorder(path.parent, identity(row)).observe(
            row.native_session,
            "item.completed",
            dict(item=dict(type="command_execution", command="git diff", status="completed", exit_code=0)),
        )
    if disable_at_report:
        from agensh_factory.models import AgentPolicy

        db.add(
            AgentPolicy(
                scope="global",
                version=2,
                actor="owner",
                profiles=db.get(AgentPolicy, ("global", 1)).profiles,
                rules=[],
                disabled_models=[disable_at_report],
            )
        )
    index(db, row, agent_text=report)
    db.flush()
    if not verification.consume(worker, db, row):
        assert report == PASS
        row.head_sha = source.head_sha
        row.checks = list(source.checks)
        git(
            path, "push", str(mirror_path(worker.settings, project)), f"{source.head_sha}:refs/heads/{branch}"
        )
        verification.publish(worker, db, row, project, run)
    db.flush()
    return row


def test_local_qa_is_independent_pinned_and_cannot_accept(client, project, worker, repository):
    first = start(client, project)
    url = project_path(project) + "/attempts/"
    with worker.sessions.begin() as db:
        dev = implement(db, worker)
        assert dev.id == first["id"]
        head = dev.head_sha
        base = dev.base_sha
    decision = dict(head_sha=head, reason="Reviewed all evidence")
    assert client.post(url + first["id"] + "/accept", json=decision).status_code == 409
    with worker.sessions.begin() as db:
        qa = verify(db, worker)
        assert qa.status == "review" and qa.head_sha == head and qa.flow["verdict"] == "pass"
        assert not db.scalar(select(Attempt.id).where(Attempt.status == "queued"))
        assert resolve(mirror_path(worker.settings, db.get(Project, project["id"])), "main") == base
        qa_id = qa.id
    response = client.post(url + qa_id + "/accept", json=decision).raise_for_status().json()
    assert response["status"] == "accepted"
    assert not (repository / "change.txt").exists()


def test_qa_rejection_returns_to_original_developer_on_exact_sha(client, project, worker):
    start(client, project)
    with worker.sessions.begin() as db:
        implement(db, worker)
        qa = verify(db, worker)
        url = project_path(project) + "/attempts/" + qa.id
        data = dict(head_sha=qa.head_sha, reason="Please handle Sunday as well", revision=True)
    child = client.post(url + "/reject", json=data).raise_for_status().json()
    assert child["agent_role"] == "developer" and child["agent_profile"]["permissions"] == "workspace-write"
    assert child["independent_qa"] and child["flow"]["head_sha"] == data["head_sha"]
    with worker.sessions.begin() as db:
        implement(db, worker, "with Sunday")
        assert verify(db, worker).status == "review"


def test_qa_failed_twice_repaired_then_asks_and_resumes_from_pin(client, project, worker):
    start(client, project)
    head = None
    for i in range(3):
        with worker.sessions.begin() as db:
            dev = implement(db, worker, text=str(i))
            if i:
                assert dev.flow["kind"] == "qa_fix" and dev.flow["round"] == i
                assert dev.flow["head_sha"] == head
            head = dev.head_sha
            qa = verify(db, worker, FAIL)
            qa_id = qa.id
            assert qa.status == ("failed" if i < 2 else "question")
    url = project_path(project) + "/attempts/" + qa_id
    assert client.get(url).json()["question_waiting"]
    data = dict(attempt_id=qa_id, answer="Cover the Sunday case too.")
    client.post(url + "/question", json=data).raise_for_status()
    client.post(url + "/question", json=data).raise_for_status()
    with worker.sessions.begin() as db:
        dev = implement(db, worker, "accepted fix")
        assert dev.flow["continued"] and dev.flow["round"] == 2
        assert dev.flow["head_sha"] == head
        assert verify(db, worker).status == "review"
        assert len(list(db.scalars(select(Attempt)))) == 8


@pytest.mark.parametrize(
    "report,tool",
    [
        (PASS, False),
        ("Looks good", True),
        ('{"verdict":"pass","evidence":[],"summary":"ok"}', True),
        (PASS.replace("Correct behavior", "token=xxx"), True),
        (PASS.replace('"pass"', '"fail","verdict":"pass"'), True),
    ],
)
def test_qa_claim_alone_or_bad_receipt_does_not_pass(client, project, worker, report, tool):
    start(client, project)
    with worker.sessions.begin() as db:
        implement(db, worker)
        row = verify(db, worker, report, tool=tool)
        assert row.status == "failed" and row.flow.get("verdict") != "pass"
        assert not db.scalar(select(Attempt.id).where(Attempt.status == "review"))
        retry = verify(db, worker, report, tool=tool)
        assert retry.status == "question"
        assert not db.scalar(select(Attempt.id).where(Attempt.status == "queued"))


def test_qa_stale_source_never_passes(client, project, worker):
    start(client, project)
    with worker.sessions.begin() as db:
        dev = implement(db, worker)
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        git(mirror, "update-ref", "refs/heads/" + dev.branch, dev.base_sha)
    with pytest.raises(Rejected), worker.sessions.begin() as db:
        verify(db, worker)


@pytest.mark.parametrize(
    "priority,path,needs_tester",
    [
        ("normal", "README.md", False),
        ("normal", "AGENTS.md", True),
        ("normal", "code.py", True),
        ("high", "README.md", True),
    ],
)
def test_adaptive_verification_uses_actual_paths_and_priority(
    client, project, worker, priority, path, needs_tester
):
    from agensh_factory import verification

    run = open_run(client, project, workflow="adaptive")
    item = task(
        client,
        project,
        priority=priority,
        agent={"role": "developer", "kind": "docs", "complexity": "simple"},
    )
    dispatch_run(client, project, run, item).raise_for_status()
    with worker.sessions.begin() as db:
        row = Admission(db, 2).next()
        head = candidate(db, worker.settings, row, "documentation", path)
        row.native_session = "author-" + row.id
        verification.publish(worker, db, row, db.get(Project, project["id"]), db.get(Run, row.run_id))
        db.flush()
        assert row.independent_qa == needs_tester
        assert row.status == ("tested" if needs_tester else "review")
        key = row.id
    url = project_path(project) + "/attempts/" + key + "/accept"
    assert client.post(url, json=dict(reason="Reviewed docs", head_sha=head)).status_code == (
        409 if needs_tester else 200
    )


def test_runner_rechecks_during_qa_cannot_be_overridden_by_a_pass(client, project, worker):
    from agensh_factory import verification

    start(client, project)
    with worker.sessions.begin() as db:
        dev = implement(db, worker)
        qa = Admission(db, 2).next()
        qa.flow = {**qa.flow, "verdict": "pass"}
        qa.native_session = "tester-" + qa.id
        qa.head_sha = dev.head_sha
        qa.base_sha = dev.base_sha
        qa.branch = "factory/" + qa.id
        qa.checks = [
            {**c, "exit_code": 1, "output": "Assertion failed on Sunday\nTOKEN=must-not-leak"}
            for c in dev.checks
        ]
        verification.suite_failed(worker, db, qa, db.get(Task, dev.task_id), db.get(Run, qa.run_id).checks)
        db.flush()
        assert qa.status == "failed" and qa.flow["verdict"] == "fail"
        retry = Admission(db, 2).next()
        assert retry.flow["round"] == 1 and retry.flow["kind"] == "qa_fix"
        assert retry.flow["head_sha"] == dev.head_sha
        prompt = instructions(worker.settings, retry, db.get(Task, dev.task_id))
        assert "Sunday" in prompt and "must-not-leak" not in prompt


@pytest.mark.parametrize("change", ["base", "head", "source", "image", "generation", "missing"])
def test_gitea_tested_pin_requires_isolated_ci_for_same_generation(client, project, worker, change):
    from agensh_factory.continuations import delivery_checks
    from agensh_factory.models import Delivery

    start(client, project)
    with worker.sessions.begin() as db:
        dev = implement(db, worker)
        run = db.get(Run, dev.run_id)
        run.delivery = "gitea"
        run.preflight = {"docker": {"ci_image_id": "pinned-image"}}
        dev.checks = [{**c, "source": "docker", "image_id": "pinned-image"} for c in dev.checks]
        ticket = Delivery(
            attempt_id=dev.id,
            project_id=project["id"],
            run_id=run.id,
            generation=dev.generation,
            base_sha=dev.base_sha,
            head_sha=dev.head_sha,
            state="tested",
            base_checks=[{**c, "head_sha": dev.base_sha} for c in dev.checks],
        )
        db.add(ticket)
        db.flush()
        delivery_checks(db, worker.settings, dev, run)
        if change == "base":
            ticket.base_checks = [{**c, "exit_code": 1} for c in ticket.base_checks]
        elif change == "head":
            dev.checks = [{**c, "head_sha": dev.base_sha} for c in dev.checks]
        elif change == "source":
            dev.checks = [{**c, "source": "runner"} for c in dev.checks]
        elif change == "image":
            ticket.base_checks = [{**c, "image_id": "another"} for c in ticket.base_checks]
        elif change == "generation":
            ticket.generation = "old"
        else:
            db.delete(ticket)
            db.flush()
        with pytest.raises(Rejected):
            delivery_checks(db, worker.settings, dev, run)


def test_tester_answer_does_not_allow_original_author_to_approve_gitea(client, project, worker):
    from agensh_factory.approval import independent

    start(client, project)
    with worker.sessions.begin() as db:
        dev = implement(db, worker)
        qa = verify(db, worker)
        qa.requested_by = "qa-responder"
        db.flush()
        assert not independent(db, qa, dev.requested_by)
        assert not independent(db, qa, "qa-responder")
        assert independent(db, qa, "third-owner")


def test_full_length_qa_packet_is_not_silently_clipped(client, project, worker):
    from agensh_factory.models import Artifact
    from agensh_factory.verification import parse

    start(client, project)
    with worker.sessions.begin() as db:
        implement(db, worker)
        qa = Admission(db, 2).next()
        packet = json.dumps(dict(verdict="pass", summary="s" * 1000, evidence=["e" * 500] * 6))
        assert len(packet) > 4000
        index(db, qa, agent_text=packet)
        db.flush()
        text = db.scalar(select(Artifact.text).where(Artifact.attempt_id == qa.id, Artifact.kind == "agent"))
        assert parse(text).verdict == "pass"


def test_qa_must_address_owner_feedback_and_revision_must_change_checkout(client, project, worker):
    from agensh_factory import continuations, plans

    start(client, project)
    requirement = "Support a separate holiday calendar"
    with worker.sessions.begin() as db:
        implement(db, worker)
        qa = verify(db, worker)
        uri = project_path(project) + "/attempts/" + qa.id
        data = dict(head_sha=qa.head_sha, reason=requirement, revision=True)
    client.post(uri + "/reject", json=data).raise_for_status()
    with worker.sessions.begin() as db:
        developer = implement(db, worker, "holiday support")
        qa = verify(db, worker, FAIL)
        assert requirement in continuations.requirements(db, qa)
        assert qa.flow["source_id"] == developer.id
        retry = Admission(db, 1).next()
        assert retry.flow["kind"] == "qa_fix"
        assert requirement in continuations.requirements(db, retry)
        index(db, retry, agent_text="All done without changes")
        assert plans.receive(db, retry, unchanged=True) == "question"


def test_refuse_unavailable_tester_before_spending_on_author(client, project, worker):
    from test_agents import configure

    configure(
        client,
        profiles={"developer": {"model": "author"}, "tester": {"model": "blocked"}},
        disabled_models=["blocked"],
    ).raise_for_status()
    run = open_run(client, project, workflow="verified")
    item = task(client, project, agent={"role": "developer"})
    response = dispatch_run(client, project, run, item)
    assert response.status_code == 409 and "model" in response.text
    with worker.sessions.begin() as db:
        assert not db.scalar(select(Attempt.id))
        assert db.get(Task, item["id"]).status == "backlog"


def test_disabled_tester_preserves_green_revision_and_can_resume_only_qa(client, project, worker):
    from test_agents import configure

    from agensh_factory import verification

    profiles = {"developer": {"model": "author"}, "tester": {"model": "reviewer"}}
    configure(client, profiles=profiles).raise_for_status()
    first = start(client, project)
    with worker.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row.id == first["id"]
        row.native_session = "developer-" + row.id
        head = candidate(db, worker.settings, row)
    configure(client, version=1, profiles=profiles, disabled_models=["reviewer"]).raise_for_status()
    with worker.sessions.begin() as db:
        row = db.get(Attempt, first["id"])
        verification.publish(worker, db, row, db.get(Project, row.project_id), db.get(Run, row.run_id))
    url = project_path(project) + "/attempts/" + first["id"]
    current = client.get(url).raise_for_status().json()
    assert current["status"] == "tested" and current["error"] and current["head_sha"] == head
    assert current["retry_stage"] == "qa" and current["command"]["retry_version"]
    payload = dict(version=current["command"]["retry_version"], idempotency_key="resume-only-verification")
    assert client.post(url + "/retry", json=payload).status_code == 409
    with worker.sessions.begin() as db:
        assert not db.scalar(select(Attempt.id).where(Attempt.status == "queued"))
        assert db.get(Task, row.task_id).status == "failed"
    configure(client, version=2, profiles=profiles).raise_for_status()
    child = client.post(url + "/retry", json=payload).raise_for_status().json()
    assert child["agent_role"] == "tester" and child["flow"]["head_sha"] == head
    assert client.post(url + "/retry", json=payload).json()["id"] == child["id"]
    assert client.post(url + "/retry", json={**payload, "fresh": True}).status_code == 409
    assert client.get(url).json()["command"]["retry_version"] is None
    with worker.sessions.begin() as db:
        qa = verify(db, worker)
        assert qa.status == "review" and qa.head_sha == head


@pytest.mark.parametrize("report,stage", [(FAIL, "qa_fix"), ("?", "qa")])
def test_tester_handoff_model_disabled_does_not_lose_receipt(client, project, worker, report, stage):
    from test_agents import configure

    profiles = {"developer": {"model": "author"}, "tester": {"model": "reviewer"}}
    configure(client, profiles=profiles).raise_for_status()
    start(client, project)
    with worker.sessions.begin() as db:
        author = implement(db, worker)
    with worker.sessions.begin() as db:
        from agensh_factory.models import Event

        tester = verify(db, worker, report, disable_at_report="author" if stage == "qa_fix" else "reviewer")
        assert tester.status == "failed"
        assert db.scalar(
            select(Event.id).where(Event.attempt_id == tester.id, Event.kind == "verification.skipped")
        )
        assert not db.scalar(select(Attempt.id).where(Attempt.status == "queued"))
        url = project_path(project) + "/attempts/" + tester.id
        assert db.get(Task, tester.task_id).status == "failed"
    current = client.get(url).raise_for_status().json()
    assert current["retry_stage"] == stage
    configure(client, version=2, profiles=profiles).raise_for_status()
    data = dict(version=current["command"]["retry_version"], idempotency_key="resume-blocked-review")
    result = client.post(url + "/retry", json=data).raise_for_status().json()
    assert result["flow"]["kind"] == stage and result["flow"]["head_sha"] == author.head_sha
    assert result["agent_role"] == ("developer" if stage == "qa_fix" else "tester")
    assert client.post(url + "/retry", json=data).json()["id"] == result["id"]


@pytest.mark.parametrize("fresh", [False, True])
def test_interrupted_tester_retries_same_pin_unless_explicitly_fresh(client, project, worker, fresh):
    start(client, project)
    with worker.sessions.begin() as db:
        author = implement(db, worker)
        tester = Admission(db, 2).next()
        assert tester.agent_role == "tester"
        tester.error = "provider interrupted"
        worker.finish(db, tester, "failed")
        url = project_path(project) + "/attempts/" + tester.id
    current = client.get(url).raise_for_status().json()
    assert current["retry_stage"] == "qa"
    payload = dict(
        version=current["command"]["retry_version"], idempotency_key="redo-interrupted-tester", fresh=fresh
    )
    child = client.post(url + "/retry", json=payload).raise_for_status().json()
    assert child["agent_role"] == ("developer" if fresh else "tester")
    assert client.post(url + "/retry", json={**payload, "fresh": not fresh}).status_code == 409
    if not fresh:
        assert child["flow"]["head_sha"] == author.head_sha
        with worker.sessions.begin() as db:
            assert verify(db, worker).status == "review"


def test_tester_instructions_follow_available_tools_and_explain_format_retry(client, project, worker):
    start(client, project)
    with worker.sessions.begin() as db:
        implement(db, worker)
        tester = Admission(db, 2).next()
        task = db.get(Task, tester.task_id)
        regular = instructions(worker.settings, tester, task)
        assert "shell command" in regular
        assert "previous verification" not in regular
        tester.runtime = "antigravity"
        tester.agent_profile = {**tester.agent_profile, "provider": "antigravity", "runtime": "antigravity"}
        tester.flow = {**tester.flow, "format_retry": True}
        limited = instructions(worker.settings, tester, task)
        assert "shell command" not in limited and "run_command" in limited
        assert "read_file" in limited
        assert "previous verification" in limited and '"evidence"' in limited
        assert tester.flow["head_sha"] in limited
        db.rollback()
