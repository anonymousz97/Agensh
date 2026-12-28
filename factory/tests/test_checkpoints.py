"""An interrupted handoff can replay trusted checks, never the completed model call."""

import pytest
from conftest import task
from sqlalchemy import select
from test_github_delivery import host as host
from test_github_workflows import agent as agent
from test_github_workflows import step
from test_plans import open_run, project_path
from test_runs import dispatch_run
from test_verification import worker as worker

from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.isolated_ci import run_suite
from agensh_factory.models import Attempt, Delivery, Event, Project, Task
from agensh_factory.recovery import recover_attempt


def interrupt_before(agent, monkeypatch, phase="check-0", *, crash=False):
    process = agent.process

    def stop(key, args, path, name, *rest, **kwargs):
        if name == phase:
            if crash:
                raise SystemExit(99)
            raise TimeoutError("Interrupted during command")
        return process(key, args, path, name, *rest, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(agent, "process", stop)
        if crash:
            with pytest.raises(SystemExit):
                step(agent)
            agent.recover()
        else:
            step(agent)


def ask_and_answer(client, root, agent, row, plan_url=None):
    from pathlib import Path

    binary = Path(agent.settings.codex_binary)
    original = binary.read_text()
    try:
        binary.write_text(
            original.partition("if 'read-only' in sys.argv:")[0]
            + """event('item.completed', item=dict(type='agent_message', text='{"question":"Which dates?"}'))
event('turn.completed', usage=dict(input_tokens=11, cached_input_tokens=4, output_tokens=3))
"""
        )
        step(agent)
    finally:
        binary.write_text(original)
    url = root + "/attempts/" + row["id"]
    question = client.get(url).raise_for_status().json()
    assert question["status"] == "question", question.get("error")
    answer = dict(attempt_id=row["id"], answer="Include Sundays.")
    endpoint = plan_url + "/answers" if plan_url else url + "/question"
    for _ in range(2):
        client.post(endpoint, json=answer).raise_for_status()
    [response] = [item for item in client.get(root + "/attempts").json() if item["status"] == "queued"]
    return response


def interrupted(client, project, agent, monkeypatch, *, workflow="manual", crash=False, clarify=False):
    root = project_path(project)
    checks = [["python3", "-c", f"print('receipt {index}')"] for index in range(2)]
    client.put(root + "/checks", json=dict(checks=checks)).raise_for_status()
    run = open_run(client, project, workflow=workflow)
    job = task(client, project, agent={"role": "developer", "kind": "feature"})
    row = dispatch_run(client, project, run, job).raise_for_status().json()
    if clarify:
        row = ask_and_answer(client, root, agent, row)
    url = root + "/attempts/" + row["id"]
    interrupt_before(agent, monkeypatch, "check-1", crash=crash)
    row = client.get(url).raise_for_status().json()
    assert row["status"] == ("unknown" if crash else "failed"), row.get("error")
    assert row["native_session"]
    return url, row


def payload(row):
    return dict(
        version=row["command"]["retry_version"],
        run_id=row["run_id"],
        generation=row["generation"],
        base_sha=row["base_sha"],
        head_sha=row["checkout"]["sha"],
        idempotency_key="verify-completed-work",
    )


@pytest.mark.parametrize("workflow", ["manual", "verified"])
def test_resume_after_crash_reuses_commit_and_redoes_entire_suite(
    client, project, agent, repository, monkeypatch, workflow
):
    url, source = interrupted(client, project, agent, monkeypatch, workflow=workflow, crash=True)
    root = project_path(project)
    endpoint = url + "/resume-checkpoint"
    base = resolve(repository, "HEAD")
    head = source["checkout"]["sha"]
    assert head != base
    checkpoint = source.get("checkpoint")
    assert checkpoint and checkpoint["state"] == "unknown"
    assert checkpoint["completed"] == [{"index": 0, "exit_code": 0}] and checkpoint["total"] == 2
    assert checkpoint["head_sha"] == head and checkpoint["generation"] == source["generation"]
    assert client.post(endpoint, json={**payload(source), "version": 5}).status_code == 409
    with agent.sessions.begin() as db:
        assert db.get(Attempt, source["id"]).slot
        recover_attempt(db, agent.settings, source["id"], "Verified stopped after interruption", True)
    source = client.get(url).raise_for_status().json()
    assert source["checkpoint"]["can_resume"] and not source["checks"] and not source["head_sha"]
    request = payload(source)
    response = client.post(endpoint, json=request)
    assert response.status_code == 202, response.text
    next_row = response.json()
    assert next_row["runtime"] == "checks" and next_row["status"] == "queued"
    assert next_row["flow"]["source_id"] == source["id"]
    assert next_row["flow"]["kind"] == "checkpoint"
    assert next_row["independent_qa"] == (workflow == "verified")
    assert client.post(endpoint, json=request).json()["id"] == next_row["id"]
    assert client.post(endpoint, json={**request, "idempotency_key": "different-key"}).status_code == 409
    step(agent)
    child_url = root + "/attempts/" + next_row["id"]
    child = client.get(child_url).raise_for_status().json()
    assert child["status"] == ("tested" if workflow == "verified" else "review"), child.get("error")
    assert not child["native_session"] and child["generation"] != source["generation"]
    assert child["head_sha"] == head and child["base_sha"] == base
    assert [c["exit_code"] for c in child["checks"]] == [0, 0]
    assert all(c["head_sha"] == head for c in child["checks"])
    assert client.get(root + "/usage").json()["budget_tokens"] == 14
    assert client.get(root + "/progress").json()["accepted"] == 0
    assert client.get(url).json()["checkpoint"]["next_id"] == next_row["id"]
    with agent.sessions() as db:
        old, new = db.get(Attempt, source["id"]), db.get(Attempt, child["id"])
        assert old.status == "failed" and old.workspace != new.workspace
        assert git(new.workspace, "show", "-s", "--format=%P", "HEAD") == base
        assert not db.get(Task, source["task_id"]).accepted_attempt_id
        audit = db.scalars(select(Event).where(Event.kind == "checkpoint.resumed")).one()
        assert audit.actor == "operator" and audit.detail["source_id"] == source["id"]
        mirror = mirror_path(agent.settings, db.get(Project, project["id"]))
    decision = dict(head_sha=head, reason="Reviewed all evidence")
    assert resolve(mirror, "main") == base
    if workflow == "verified":
        assert client.post(child_url + "/accept", json=decision).status_code == 409
        step(agent)
        [qa] = [a for a in client.get(root + "/attempts").json() if a["agent_role"] == "tester"]
        assert qa["status"] == "review", qa.get("error")
        assert qa["native_session"] != source["native_session"] and qa["flow"]["verdict"] == "pass"
        assert qa["flow"]["source_id"] == child["id"] and qa["head_sha"] == head
        assert client.get(root + "/usage").json()["budget_tokens"] == 28
        child_url = root + "/attempts/" + qa["id"]
    assert client.post(child_url + "/accept", json={**decision, "head_sha": base}).status_code == 409
    if workflow == "manual":
        # The private fast-forward can outlive a failed database commit.
        git(mirror, "update-ref", "refs/heads/main", head, base)
    client.post(child_url + "/accept", json=decision).raise_for_status()
    assert client.post(endpoint, json=request).json()["id"] == next_row["id"]
    assert resolve(mirror, "main") == head
    assert resolve(repository, "HEAD") == base and not git(repository, "status", "--porcelain")


def test_github_rechecks_base_and_head_before_protected_review(
    client, project, agent, repository, monkeypatch, host
):
    from pathlib import Path

    from test_github_delivery import refresh, start
    from test_integration import request, reviewer

    from agensh_factory import isolated_ci

    root = project_path(project)
    peer = reviewer(client, project)
    run = start(client, project, agent, runtime="codex", workflow="manual")
    binary = Path(agent.settings.codex_binary)
    binary.write_text(binary.read_text().replace("Path(key+'.txt')", "Path('AGENTS.md')"))
    row = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    url = root + "/attempts/" + row["id"]
    observed = []

    def interrupt(worker, config, attempt, path, sha, *, base=False):
        observed.append((attempt.id, base, sha))
        result = run_suite(worker, config, attempt, path, sha, base=base)
        if not base and attempt.id == row["id"]:
            raise TimeoutError("Head CI interrupted before result validation")
        return result

    # Undo these nested doubles before the outer GitHub fixture restores real Docker CI.
    with monkeypatch.context() as ci:
        ci.setattr(isolated_ci, "execute", lambda *a: (0, "fixture"))
        ci.setattr(isolated_ci, "remaining", lambda *a: [])
        ci.setattr(isolated_ci, "run_suite", interrupt)
        step(agent)
        source = client.get(url).raise_for_status().json()
        head = source["head_sha"]
        base = resolve(repository, "HEAD")
        assert source["delivery"]["state"] == "blocked" and not source["checks"]
        assert not host.pushes and not host.pulls
        assert source["checkpoint"]["can_resume"], source["checkpoint"]
        assert source["checkpoint"]["completed"] == [{"index": 0, "exit_code": 0}]
        with agent.sessions.begin() as db:
            ticket = db.get(Delivery, source["id"])
            original = ticket.external
            ticket.external = {**original, "state": "pushing"}
        assert client.post(url + "/resume-checkpoint", json=payload(source)).status_code == 409
        with agent.sessions.begin() as db:
            db.get(Delivery, source["id"]).external = original
        assert peer.post(url + "/resume-checkpoint", json=payload(source)).status_code == 409
        child = client.post(url + "/resume-checkpoint", json=payload(source)).raise_for_status().json()
        step(agent)
    child_url = root + "/attempts/" + child["id"]
    item = client.get(child_url).raise_for_status().json()
    assert item["status"] == "review", item.get("error")
    assert observed == [
        (row["id"], True, base),
        (row["id"], False, head),
        (child["id"], True, base),
        (child["id"], False, head),
    ]
    assert item["delivery"]["protected_paths"] == ["AGENTS.md"]
    assert item["checks"][0]["source"] == "docker" and item["checks"][0]["head_sha"] == head
    assert client.get(root + "/usage").json()["budget_tokens"] == 14
    assert request(client, project, item, head).status_code == 409
    assert (
        peer.post(child_url + "/accept", json=dict(head_sha=head, reason="Pending review")).status_code == 409
    )
    step(agent)
    assert not host.pushes and not host.pulls
    peer.post(
        child_url + "/accept",
        json=dict(head_sha=head, reason="Explicitly reviewed AGENTS.md", confirm_protected=True),
    ).raise_for_status()
    step(agent)
    assert len(host.pushes) == len(host.pulls) == 1
    assert host.pulls[1]["head"]["sha"] == head
    assert client.get(root + "/progress").json()["accepted"] == 0
    merged = host.merge()
    assert refresh(peer, project, agent, item)["status"] == "review"
    host.green()
    result = refresh(peer, project, agent, item)
    assert result["status"] == "accepted", result.get("delivery")
    assert result["delivery"]["receipt"]["merge_sha"] == merged
    assert resolve(repository, "HEAD") == base and not git(repository, "status", "--porcelain")


def test_checkpoint_allows_only_audited_tester_answers_after_resume(client, project, agent, monkeypatch):
    root = project_path(project)
    url, source = interrupted(client, project, agent, monkeypatch, workflow="verified", clarify=True)
    child = client.post(url + "/resume-checkpoint", json=payload(source)).raise_for_status().json()
    step(agent)
    [first] = [a for a in client.get(root + "/attempts").json() if a["agent_role"] == "tester"]
    second = ask_and_answer(client, root, agent, first)
    final = ask_and_answer(client, root, agent, second)
    step(agent)
    url = root + "/attempts/" + final["id"]
    qa = client.get(url).raise_for_status().json()
    assert qa["status"] == "review" and qa["flow"]["verdict"] == "pass"
    assert qa["flow"]["source_id"] == child["id"] and qa["head_sha"] == payload(source)["head_sha"]
    decision = dict(head_sha=qa["head_sha"], reason="Checked the original change and all answers")
    with agent.sessions() as db:
        messages = db.get(Task, source["task_id"]).plan_dialogue
        assert len(messages) == 3
        event = db.scalars(
            select(Event).where(Event.kind == "task.answered", Event.attempt_id == second["id"])
        ).one()
        asked = db.scalars(
            select(Event).where(Event.kind == "task.question", Event.attempt_id == first["id"])
        ).one()
    for model, key, field, value in [
        (Task, source["task_id"], "plan_dialogue", [{**messages[0], "answer": "Other"}, *messages[1:]]),
        (Task, source["task_id"], "plan_dialogue", [*messages[:-1], {**messages[-1], "answer": "Other"}]),
        (Task, source["task_id"], "plan_dialogue", messages[:-1]),
        (Task, source["task_id"], "plan_dialogue", [*messages, messages[-1]]),
        (Attempt, first["id"], "flow", {**first["flow"], "source_id": source["id"]}),
        (Attempt, first["id"], "agent_role", "developer"),
        (Attempt, first["id"], "run_id", None),
        (Attempt, first["id"], "generation", "9" * 32),
        (Event, asked.id, "detail", {**asked.detail, "task_id": source["id"]}),
        (Event, event.id, "actor", "other"),
    ]:
        with agent.sessions.begin() as db:
            obj = db.get(model, key)
            old = getattr(obj, field)
            setattr(obj, field, value)
        assert client.post(url + "/accept", json=decision).status_code == 409, field
        with agent.sessions.begin() as db:
            setattr(db.get(model, key), field, old)
    accepted = client.post(url + "/accept", json=decision)
    assert accepted.status_code == 200, accepted.text
    assert client.get(root + "/progress").json()["accepted"] == 1


def test_unconfirmed_attempt_or_changed_pin_cannot_pass_final_review(client, project, agent, monkeypatch):
    url, source = interrupted(client, project, agent, monkeypatch, workflow="verified")
    child = client.post(url + "/resume-checkpoint", json=payload(source)).raise_for_status().json()
    step(agent)
    step(agent)
    root = project_path(project)
    [qa] = [row for row in client.get(root + "/attempts").json() if row["agent_role"] == "tester"]
    assert qa["status"] == "review" and qa["flow"]["source_id"] == child["id"]
    for kind in ("checkpoint.saved", "checkpoint.resumed"):
        with agent.sessions.begin() as db:
            event = db.scalars(select(Event).where(Event.kind == kind)).one()
            original = event.detail
            event.detail = {**original, "head_sha": source["base_sha"]}
        assert (
            client.post(
                root + "/attempts/" + qa["id"] + "/accept",
                json=dict(head_sha=qa["head_sha"], reason="Should reject missing checkpoint audit"),
            ).status_code
            == 409
        )
        with agent.sessions.begin() as db:
            db.get(Event, event.id).detail = original
    with agent.sessions() as db:
        mirror = mirror_path(agent.settings, db.get(Project, project["id"]))
    git(mirror, "update-ref", "refs/factory/checkpoints/" + source["id"], source["base_sha"])
    assert (
        client.post(
            root + "/attempts/" + qa["id"] + "/accept",
            json=dict(head_sha=qa["head_sha"], reason="Should remain blocked"),
        ).status_code
        == 409
    )
    assert resolve(mirror, "main") == source["base_sha"]


def test_access_scope_concurrent_claim_and_permission_revocation(
    client, project, agent, repository, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor

    from test_auth import member

    url, source = interrupted(client, project, agent, monkeypatch)
    endpoint = url + "/resume-checkpoint"
    root = project_path(project)
    command = payload(source)
    peer = member(client)
    assert peer.post(endpoint, json=command).status_code == 403
    grant = root + "/members/alice"
    client.put(grant, json={"role": "viewer"}).raise_for_status()
    view = peer.get(url).raise_for_status().json()
    assert view["checkpoint"]["state"] == "restricted"
    assert not view["checkpoint"]["can_resume"]
    assert not {"policy", "digest", "slot"}.intersection(view["checkpoint"])
    assert "worker_checkpoint" not in view and str(agent.settings.data) not in str(view)
    assert "receipt 0" not in str(view)
    assert peer.post(endpoint, json=command).status_code == 403
    client.put(grant, json={"role": "operator"}).raise_for_status()
    assert peer.get(url).json()["checkpoint"]["can_resume"]
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    assert client.post(endpoint.replace(project["id"], other["id"]), json=command).status_code == 409
    assert peer.post(endpoint.replace(project["id"], other["id"]), json=command).status_code == 403
    for key, value in (
        ("generation", "c" * 32),
        ("run_id", None),
        ("head_sha", "b" * 40),
        ("base_sha", "a" * 40),
        ("version", command["version"] + 1),
    ):
        assert peer.post(endpoint, json={**command, key: value}).status_code == 409
    assert peer.post(endpoint, json={**command, "runtime": "codex"}).status_code == 422
    with ThreadPoolExecutor(max_workers=2) as pool:
        outputs = list(
            pool.map(
                lambda k: peer.post(endpoint, json={**command, "idempotency_key": k}),
                ("concurrent-key-1", "concurrent-key-2"),
            )
        )
    assert sorted(r.status_code for r in outputs) == [202, 409]
    winner = next(r for r in outputs if r.status_code == 202)
    assert (
        client.post(
            endpoint, json={**command, "idempotency_key": "concurrent-key-" + str(outputs.index(winner) + 1)}
        ).status_code
        == 409
    )
    client.delete(grant).raise_for_status()
    step(agent)
    attempts = client.get(root + "/attempts").json()
    assert len(attempts) == 2
    assert attempts[0]["status"] in ("failed", "cancelled") and not attempts[0]["checks"]
    assert not (agent.settings.data / "attempts" / winner.json()["id"] / "work").exists()


def test_changed_evidence_dirty_or_live_checkout_cannot_resume(client, project, agent, monkeypatch):
    import json
    import os

    url, source = interrupted(client, project, agent, monkeypatch)
    root = agent.settings.data / "attempts" / source["id"]
    path = root / "work"
    request = payload(source)

    def denied():
        assert client.post(url + "/resume-checkpoint", json=request).status_code == 409
        assert not client.get(url).raise_for_status().json()["checkpoint"]["can_resume"]

    for name in ("execution.receipt", "process.json", "agent.log"):
        file = root / name
        before = file.read_bytes()
        file.unlink()
        denied()
        file.write_bytes(before)
    receipt = root / "execution.receipt"
    original = json.loads(receipt.read_text())
    receipt.write_text(json.dumps({**original, "generation": "b" * 32}))
    denied()
    receipt.write_text(json.dumps(original))
    process = root / "process.json"
    before = json.loads(process.read_text())
    process.write_text(json.dumps({**before, "pid": os.getpgrp()}))
    denied()
    process.write_text(json.dumps(before))
    (path / "stray.txt").touch()
    denied()
    (path / "stray.txt").unlink()
    readme = path / "README.md"
    previous = readme.read_text()
    readme.write_text("changed outside of the original agent")
    denied()
    git(path, "add", "README.md")
    readme.write_text(previous)
    denied()
    git(path, "add", "README.md")
    assert client.get(url).json()["checkpoint"]["can_resume"]
    with agent.sessions() as db:
        mirror = mirror_path(agent.settings, db.get(Project, project["id"]))
    git(mirror, "update-ref", "refs/heads/main", request["head_sha"], request["base_sha"])
    denied()
    assert len(client.get(project_path(project) + "/attempts").json()) == 1


def test_run_task_budget_and_policy_changes_fence_the_command(client, project, agent, monkeypatch):
    from agensh_factory.models import Run

    url, source = interrupted(client, project, agent, monkeypatch)
    endpoint = url + "/resume-checkpoint"
    body = payload(source)
    for model, key, field, changed in [
        (Run, "run_id", "state", "paused"),
        (Run, "run_id", "desired_state", "stopped"),
        (Run, "run_id", "token_limit", 14),
        (Run, "run_id", "checks", [["false"]]),
        (Run, "run_id", "setup", [["echo", "different"]]),
        (Run, "run_id", "workflow", "verified"),
        (Project, "project_id", "require_pr", True),
        (Attempt, "id", "generation", "f" * 32),
        (Attempt, "id", "worker_checkpoint", {"head_sha": body["head_sha"]}),
        (Attempt, "id", "native_session", "other"),
        (Attempt, "id", "requested_by", "alice"),
        (Task, "task_id", "version", source["request_version"] + 4),
        (Task, "task_id", "criteria", "different"),
        (Task, "task_id", "plan_dialogue", [{"answer": "unverified"}]),
    ]:
        with agent.sessions.begin() as db:
            obj = db.get(model, source[key])
            before = getattr(obj, field)
            setattr(obj, field, changed)
        try:
            current = client.get(url).raise_for_status().json()
            assert not current["checkpoint"]["can_resume"], field
            assert client.post(endpoint, json=body).status_code == 409, field
        finally:
            with agent.sessions.begin() as db:
                setattr(db.get(model, source[key]), field, before)
    child = client.post(endpoint, json=body).raise_for_status().json()
    with agent.sessions() as db:
        mirror = mirror_path(agent.settings, db.get(Project, project["id"]))
    git(mirror, "update-ref", "refs/heads/main", body["head_sha"])
    step(agent)
    row = client.get(project_path(project) + "/attempts/" + child["id"]).json()
    assert row["status"] == "failed" and not row["checks"]
    assert client.get(project_path(project) + "/usage").json()["budget_tokens"] == 14


def test_quota_holds_only_the_independent_tester_and_does_not_recharge_author(
    client, project, agent, monkeypatch
):
    from test_provider_availability import sample

    from agensh_factory.models import Run

    url, source = interrupted(client, project, agent, monkeypatch, workflow="verified")
    with agent.sessions.begin() as db:
        db.get(Run, source["run_id"]).auto_recover = True
        sample(db, allowed=False)
    child = client.post(url + "/resume-checkpoint", json=payload(source)).raise_for_status().json()
    step(agent)
    step(agent)
    root = project_path(project)
    qa, checked, previous = client.get(root + "/attempts").json()
    assert previous["id"] == source["id"]
    assert checked["id"] == child["id"] and checked["status"] == "tested"
    assert checked["reservation_tokens"] == 0 and not checked["native_session"]
    assert qa["agent_role"] == "tester" and qa["status"] == "queued"
    assert qa["waiting"]["reason"] == "quota_exhausted" and not qa["slot"]
    assert client.get(root + "/usage").json()["budget_tokens"] == 14
    with agent.sessions.begin() as db:
        sample(db, allowed=True)
    step(agent)
    assert client.get(root + "/attempts/" + qa["id"]).json()["status"] == "review"
    assert client.get(root + "/usage").json()["budget_tokens"] == 28


@pytest.mark.parametrize("workflow", ["integrated", "parallel"])
def test_plan_checkpoint_binds_every_staged_input_and_requires_fresh_tester(
    client, project, repository, agent, monkeypatch, workflow
):
    from test_integrated_plan import integrated
    from test_integrated_plan import step as staged
    from test_parallel_plan import parallel, roots

    if workflow == "parallel":
        _, plan_url, _, mirror = parallel(client, project, agent)
        key, parents = roots(agent)
        required = [p.id for p in parents]
    else:
        _, plan_url = integrated(client, project, agent)
        first, _ = staged(agent, 1)
        second, _ = staged(agent, 2, first)
        required = [second]
        with agent.sessions() as db:
            key = db.scalars(select(Attempt.id).where(Attempt.status == "queued")).one()
            mirror = mirror_path(agent.settings, db.get(Project, project["id"]))
    root = project_path(project)
    url = root + "/attempts/" + key
    interrupt_before(agent, monkeypatch)
    row = client.get(url).raise_for_status().json()
    assert row["status"] == "failed" and row["native_session"], row.get("error")
    cp = row.get("checkpoint")
    assert cp and cp["can_resume"], cp
    assert [pin["source_id"] for pin in cp["inputs"]] == required
    base = resolve(repository, "main")
    for upstream in cp["inputs"]:
        assert git(mirror, "merge-base", upstream["head_sha"], cp["head_sha"]) == upstream["head_sha"]
    held = required[-1]
    with agent.sessions.begin() as db:
        parent = db.get(Attempt, held)
        checks, parent.checks = parent.checks, []
    assert client.post(url + "/resume-checkpoint", json=payload(row)).status_code == 409
    with agent.sessions.begin() as db:
        db.get(Attempt, held).checks = checks
    resumed = client.post(url + "/resume-checkpoint", json=payload(row)).raise_for_status().json()
    assert resumed["independent_qa"] and resumed["runtime"] == "checks"
    step(agent)
    checked = client.get(root + "/attempts/" + resumed["id"]).json()
    assert checked["status"] == "tested", checked.get("error")
    assert checked["head_sha"] == cp["head_sha"]
    if workflow == "parallel":
        [pending] = [a for a in client.get(root + "/attempts").json() if a["status"] == "queued"]
        ask_and_answer(client, root, agent, pending, plan_url)
    step(agent)
    [qa] = [
        a
        for a in client.get(root + "/attempts").json()
        if a["task_id"] == row["task_id"] and a["agent_role"] == "tester" and a["status"] == "review"
    ]
    assert qa["status"] == "review" and qa["flow"]["verdict"] == "pass", qa.get("error")
    assert qa["native_session"] != row["native_session"]
    assert client.get(root + "/progress").json()["accepted"] == 0
    decision = dict(head_sha=cp["head_sha"], reason="Reviewed all plan inputs and QA")
    approve = root + "/attempts/" + qa["id"] + "/accept"
    with agent.sessions.begin() as db:
        parent = db.get(Attempt, held)
        previous, parent.flow = parent.flow, {**parent.flow, "verdict": "inconclusive"}
    assert client.post(approve, json=decision).status_code == 409
    assert resolve(mirror, "main") == base
    with agent.sessions.begin() as db:
        db.get(Attempt, held).flow = previous
    if workflow == "parallel":
        git(mirror, "update-ref", "refs/heads/main", cp["head_sha"], base)
    client.post(approve, json=decision).raise_for_status()
    assert resolve(mirror, "main") == cp["head_sha"] and resolve(repository, "main") == base
    assert client.get(plan_url).json()["state"] == "completed"
    assert client.get(root + "/progress").json()["accepted"] == 3


def test_failed_direct_checkpoint_cannot_silently_retry_the_unchanged_baseline(
    client, project, agent, monkeypatch
):
    from conftest import dispatch
    from test_provider_availability import sample

    with agent.sessions.begin() as db:
        sample(db)
    root = project_path(project)
    client.put(
        root + "/checks", json=dict(checks=[["python3", "-c", "raise SystemExit(1)"]])
    ).raise_for_status()
    source = dispatch(client, project, task(client, project), runtime="codex").raise_for_status().json()
    url = root + "/attempts/" + source["id"]
    interrupt_before(agent, monkeypatch)
    row = client.get(url).json()
    command = {**payload(row), "idempotency_key": "s" * 60}
    child = client.post(url + "/resume-checkpoint", json=command).raise_for_status().json()
    assert child["run_id"] is None and len(child["idempotency_key"]) <= 100
    step(agent)
    path = root + "/attempts/" + child["id"]
    result = client.get(path).json()
    assert result["status"] == "failed" and result["checks"][0]["exit_code"] == 1
    assert result["head_sha"] == command["head_sha"] and not result["native_session"]
    assert client.get(root + "/usage").json()["budget_tokens"] == 14
    assert len(client.get(root + "/attempts").json()) == 2
    retry = dict(version=result["command"]["retry_version"], idempotency_key="manual-fresh-start")
    assert client.post(path + "/retry", json=retry).status_code == 409
    next_agent = client.post(path + "/retry", json={**retry, "use_agent": True}).raise_for_status().json()
    assert next_agent["runtime"] == "codex" and not next_agent["flow"]


def test_checkpoint_archive_keeps_commit_but_never_restores_execution_authority(
    client, project, agent, monkeypatch, tmp_path
):
    from fastapi.testclient import TestClient
    from test_restore import new_sqlite

    from agensh_factory import backup, db, restore, restore_state
    from agensh_factory.api import create_app

    url, source = interrupted(client, project, agent, monkeypatch)
    archive = tmp_path / "archive"
    manifest = backup.backup(agent.settings, agent.sessions, archive)
    target = new_sqlite(agent.settings, tmp_path / "restored")
    engine, sessions = db.connect(target.database_url)
    try:
        restore.restore(target, sessions, archive)
        with sessions.begin() as session:
            restored = session.get(Attempt, source["id"])
            assert not restored.workspace and restored.checkout["state"] == "retired"
            repo = mirror_path(target, session.get(Project, project["id"]))
            assert resolve(repo, "refs/factory/checkpoints/" + source["id"]) == payload(source)["head_sha"]
            restore_state.release(session, target, manifest["id"], "Verified old host", True, True)
        with TestClient(create_app(target), headers={"x-factory-request": "1"}) as after:
            after.post(
                "/api/login", json={"username": "operator", "password": "test-password-123"}
            ).raise_for_status()
            assert after.get(url).json()["checkpoint"]["state"] == "blocked"
            assert after.post(url + "/resume-checkpoint", json=payload(source)).status_code == 409
    finally:
        engine.dispose()


def test_acp_turn_is_completed_once_and_interruption_preserves_its_usage(
    client, project, settings, agent, monkeypatch
):
    from agensh_factory.models import Run

    root = project_path(project)
    run = open_run(client, project, runtime="agensh", model="fixture-primary", timeout=20)
    with agent.sessions.begin() as db:
        db.get(Run, run["id"]).preflight = {"harness_version": "codex-cli 0.180.0"}
    row = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    url = root + "/attempts/" + row["id"]
    interrupt_before(agent, monkeypatch)
    original = client.get(url).json()
    assert original["status"] == "failed" and original["native_session"] == "fixture-acp-thread", original[
        "error"
    ]
    assert original["checkpoint"]["can_resume"]
    receipt = settings.data / "attempts" / row["id"] / "acp" / "receipt.json"
    previous = receipt.read_bytes()
    receipt.write_bytes(previous.replace(b"completed", b"running"))
    assert client.post(url + "/resume-checkpoint", json=payload(original)).status_code == 409
    receipt.write_bytes(previous)
    child = client.post(url + "/resume-checkpoint", json=payload(original)).raise_for_status().json()
    step(agent)
    current = client.get(root + "/attempts/" + child["id"]).json()
    assert current["status"] == "review" and current["head_sha"] == payload(original)["head_sha"]
    assert not current["native_session"] and not (settings.data / "attempts" / child["id"] / "acp").exists()
    assert client.get(root + "/usage").json()["budget_tokens"] == 14
    assert len([e for e in client.get(root + "/events").json() if e["kind"] == "attempt.granted"]) == 1


def test_pre_receipt_redelivery_preserves_only_the_checks_authority(client, project, agent, monkeypatch):
    from test_safe_recovery import claim

    from agensh_factory.models import Run

    url, source = interrupted(client, project, agent, monkeypatch)
    with agent.sessions.begin() as db:
        db.get(Run, source["run_id"]).auto_recover = True
    endpoint = url + "/resume-checkpoint"
    command = payload(source)
    first = client.post(endpoint, json=command).raise_for_status().json()
    assert claim(agent)[0] == first["id"]
    agent.recover()
    step(agent)
    root = project_path(project)
    current, lost, _ = client.get(root + "/attempts").json()
    assert lost["status"] == "failed" and not lost["received_at"]
    assert current["recovery"]["previous_id"] == lost["id"]
    assert current["runtime"] == "checks" and current["status"] == "review", current["error"]
    assert current["head_sha"] == command["head_sha"]
    assert client.post(endpoint, json=command).json()["id"] == first["id"]
    assert client.get(url).json()["checkpoint"]["next_id"] == current["id"]
    assert client.get(root + "/usage").json()["budget_tokens"] == 14


def test_mid_turn_failure_never_creates_a_reusable_checkpoint(client, project, agent):
    from pathlib import Path

    from agensh_factory.models import Run

    run = open_run(client, project)
    source = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    url = project_path(project) + "/attempts/" + source["id"]
    binary = Path(agent.settings.codex_binary)
    binary.write_text(
        binary.read_text().replace("event('turn.completed'", "sys.exit(7)\nevent('turn.completed'")
    )
    step(agent)
    row = client.get(url).json()
    assert row["status"] == "failed" and row["native_session"] and not row["checks"]
    assert row["checkpoint"] == {"state": "unavailable", "can_resume": False, "reason": "no_confirmed_commit"}
    assert client.post(url + "/resume-checkpoint", json=payload(row)).status_code == 409
    with agent.sessions.begin() as db:
        db.get(Run, row["run_id"]).delivery = "gitea"
    assert client.get(url).json()["checkpoint"]["reason"] == "unsupported_delivery"
