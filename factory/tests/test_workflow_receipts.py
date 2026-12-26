"""Verify how a Codex exec reply becomes evidence and an operator question."""

import json

import pytest
from conftest import task
from sqlalchemy import select
from test_codex_telemetry import END, START, THREAD
from test_plans import open_run, project_path
from test_runs import dispatch_run

from agensh_factory import plans
from agensh_factory.db import write
from agensh_factory.models import Artifact, Attempt, Task
from agensh_factory.runner import Runner
from agensh_factory.scheduler import Admission


@pytest.fixture
def codex_attempt(client, project, settings):
    run = open_run(client, project)
    queued = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    sessions = client.app.state.sessions
    with sessions.begin() as db:
        row = Admission(db, 1, settings).next()
        assert row and row.id == queued["id"]
        assert row.runtime == "codex" and row.status == "running" and row.slot == 1 and row.generation
    log = settings.data / "attempts" / queued["id"] / "agent.log"
    log.parent.mkdir(parents=True)
    return sessions, queued, log


def write_events(log, *events):
    with log.open("a", encoding="utf-8") as stream:
        for event in events:
            stream.write(json.dumps(event) + "\n")


def completed_item(text, *, kind="agent_message", **fields):
    return {"type": "item.completed", "item": {"type": kind, "text": text, **fields}}


def agent_artifacts(db, attempt_id):
    return db.scalars(
        select(Artifact).where(Artifact.attempt_id == attempt_id, Artifact.kind == "agent")
    ).all()


def test_codex_receipt_keeps_only_the_last_public_reply(codex_attempt):
    sessions, queued, log = codex_attempt
    attempt_id = queued["id"]
    final_reply = '{"question": "Dùng thứ Sáu hay thứ Bảy?"}'
    write_events(
        log,
        THREAD,
        START,
        completed_item('{"question":"Use the older answer?"}', phase="final_answer"),
        completed_item(final_reply, phase="final_answer"),
        completed_item('{"question":"Use the progress update?"}', phase="commentary"),
        completed_item('{"question":"Use private reasoning?"}', kind="reasoning"),
    )
    with sessions.begin() as db:
        assert not Runner.capture_usage(db, db.get(Attempt, attempt_id), log, reason=None)
        assert not agent_artifacts(db, attempt_id)

    write_events(log, END, completed_item('{"question":"Use the late answer?"}', phase="final_answer"))
    with sessions.begin() as db:
        assert Runner.capture_usage(db, db.get(Attempt, attempt_id), log, reason="completed")
        [artifact] = agent_artifacts(db, attempt_id)
        assert (artifact.position, artifact.text) == (0, final_reply)
        receipt = (artifact.id, artifact.digest, artifact.captured_at)

    with sessions.begin() as db:
        assert Runner.capture_usage(db, db.get(Attempt, attempt_id), log, reason="completed")
        [artifact] = agent_artifacts(db, attempt_id)
        assert (artifact.position, artifact.text) == (0, final_reply)
        assert (artifact.id, artifact.digest, artifact.captured_at) == receipt


def test_codex_receipt_accepts_legacy_reply_without_phase(codex_attempt):
    sessions, queued, log = codex_attempt
    reply = '{"question":"Which format should I use?"}'
    write_events(log, THREAD, START, completed_item(reply), END)
    with sessions.begin() as db:
        assert Runner.capture_usage(db, db.get(Attempt, queued["id"]), log, reason="completed")
        [artifact] = agent_artifacts(db, queued["id"])
        assert (artifact.position, artifact.text) == (0, reply)


@pytest.mark.parametrize("blank", ["", "   "], ids=["empty", "whitespace"])
def test_codex_receipt_keeps_valid_reply_before_blank_final_answer(codex_attempt, blank):
    sessions, queued, log = codex_attempt
    attempt_id = queued["id"]
    reply = '  {"question":"Which date should I use?"}  '
    write_events(
        log,
        THREAD,
        START,
        completed_item(reply, phase="final_answer"),
        completed_item(blank, phase="final_answer"),
        END,
    )

    with sessions.begin() as db:
        assert Runner.capture_usage(db, db.get(Attempt, attempt_id), log, reason="completed")
        [artifact] = agent_artifacts(db, attempt_id)
        assert (artifact.position, artifact.text) == (0, reply)


@pytest.mark.parametrize("reply", ["Analysis complete.", None], ids=["plain-text", "no-reply"])
def test_codex_receipt_excludes_questions_before_turn_start(codex_attempt, reply):
    sessions, queued, log = codex_attempt
    attempt_id = queued["id"]
    write_events(
        log,
        THREAD,
        completed_item('{"question":"Use a question from before the turn?"}', phase="final_answer"),
        START,
    )
    if reply is not None:
        write_events(log, completed_item(reply, phase="final_answer"))
    write_events(log, END)

    with sessions.begin() as db:
        assert Runner.capture_usage(db, db.get(Attempt, attempt_id), log, reason="completed")
        artifacts = agent_artifacts(db, attempt_id)
        assert [(artifact.position, artifact.text) for artifact in artifacts] == (
            [] if reply is None else [(0, reply)]
        )


def test_confirmed_codex_question_reaches_inbox_and_is_answered_once(
    codex_attempt, client, project, settings
):
    sessions, queued, log = codex_attempt
    attempt_id, task_id = queued["id"], queued["task_id"]
    attempt_url = f"{project_path(project)}/attempts/{attempt_id}"
    question_url = attempt_url + "/question"
    inbox_url = "/api/pending-plan-questions"
    question = "Dùng thứ Sáu hay thứ Bảy?"
    final_reply = json.dumps({"question": question}, ensure_ascii=False)
    final_line = json.dumps(completed_item(final_reply, phase="final_answer"), ensure_ascii=False) + "\n"
    split = final_line.index(question) + len(question) // 2
    write_events(log, THREAD, START, completed_item('{"question":"Use Sunday?"}', phase="commentary"))

    for chunk in (final_line[:split], final_line[split:]):
        with log.open("a", encoding="utf-8") as stream:
            stream.write(chunk)
        with write(sessions) as db:
            assert not Runner.capture_usage(db, db.get(Attempt, attempt_id), log, reason=None)
            assert not agent_artifacts(db, attempt_id)
        assert client.get(inbox_url).raise_for_status().json()["questions"] == []
        assert client.get(question_url).status_code == 409

    write_events(log, END)
    runner = Runner(settings)
    try:
        # Runner.execute commits the confirmed receipt before consuming the reply.
        with write(runner.sessions) as db:
            assert runner.capture_usage(db, db.get(Attempt, attempt_id), log, reason="completed")
        with write(runner.sessions) as db:
            assert plans.consume(runner, db, db.get(Attempt, attempt_id), unchanged=True)
    finally:
        runner.pool.shutdown()
        runner.engine.dispose()

    attempt = client.get(attempt_url).raise_for_status().json()
    assert attempt["status"] == "question" and attempt["question_waiting"]
    assert attempt["slot"] is None and attempt["ended_at"] is not None
    [notice] = client.get(inbox_url).raise_for_status().json()["questions"]
    assert (notice["kind"], notice["project_id"], notice["task_id"], notice["attempt_id"]) == (
        "clarify",
        project["id"],
        task_id,
        attempt_id,
    )
    assert notice["plan_id"] is None
    detail = client.get(question_url).raise_for_status().json()
    assert detail["task_id"] == task_id and detail["question"] == question

    write_events(log, completed_item('{"question":"Use Monday?"}', phase="final_answer"))
    with write(sessions) as db:
        assert Runner.capture_usage(db, db.get(Attempt, attempt_id), log, reason="completed")
        [artifact] = agent_artifacts(db, attempt_id)
        assert artifact.text == final_reply
    assert client.get(question_url).raise_for_status().json() == detail
    assert client.get(inbox_url).raise_for_status().json()["questions"] == [notice]

    payload = {"attempt_id": attempt_id, "answer": "Thứ Sáu"}
    response = client.post(question_url, json=payload)
    assert response.status_code == 202
    with sessions() as db:
        [saved] = db.get(Task, task_id).plan_dialogue
        assert (saved["attempt_id"], saved["question"], saved["answer"], saved["answered_by"]) == (
            attempt_id,
            question,
            payload["answer"],
            settings.username,
        )

    replay = client.post(question_url, json=payload)
    assert replay.status_code == 202 and replay.json() == response.json()
    assert client.post(question_url, json={**payload, "answer": "Thứ Bảy"}).status_code == 409
    with sessions() as db:
        assert db.get(Task, task_id).plan_dialogue == [saved]
        [followup] = db.scalars(select(Attempt).where(Attempt.task_id == task_id, Attempt.id != attempt_id))
        assert followup.status == "queued" and followup.run_id == queued["run_id"]
        assert followup.requested_by == settings.username
        assert followup.idempotency_key == f"answer:{attempt_id}"

    assert client.get(inbox_url).raise_for_status().json()["questions"] == []
    assert client.get(question_url).status_code == 409
