"""Fault-boundary tests on Agensh events/receiver. Live Codex evidence is recorded separately."""

import json

import pytest
from conftest import task
from sqlalchemy import select
from test_runs import create_run, dispatch_run

from agensh_factory.acp_runtime import adapter, load_core
from agensh_factory.acp_telemetry import ingest
from agensh_factory.acp_worker import receive
from agensh_factory.db import connect
from agensh_factory.models import Attempt, Usage
from agensh_factory.runner import Fenced, Runner


def prepare(client, project, settings):
    run = create_run(client, project, runtime="agensh")
    item = task(client, project)
    queued = dispatch_run(client, project, run, item).json()
    engine, sessions = connect(settings.database_url)
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        row.generation, row.status = "generation-1", "running"
    directory = settings.data / "attempts" / queued["id"] / "acp"
    directory.mkdir(parents=True)
    return engine, sessions, queued, directory


def entry(queued, seq, kind, **values):
    return {
        "agent": queued["id"],
        "session": "generation-1",
        "seq": seq,
        "at_ms": 1000000,
        "event": kind,
        **values,
    }


def test_event_ingestion_is_fenced_transactional_and_replay_safe(client, project, settings):
    engine, sessions, queued, directory = prepare(client, project, settings)
    usage = entry(
        queued, 2, "model.usage", usage={"input_tokens": 35, "output_tokens": 4, "cached_input_tokens": 25}
    )
    (directory / "events.jsonl").write_text(
        "\n".join(
            json.dumps(item)
            for item in [entry(queued, 1, "session.native", native_session="native-session-1"), usage, usage]
        )
        + "\n"
    )
    with pytest.raises(RuntimeError):
        with sessions.begin() as db:
            ingest(db, settings, db.get(Attempt, queued["id"]))
            raise RuntimeError("Crash before cursor transaction committed")
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert row.telemetry_offset == 0
        assert ingest(db, settings, row) == 2
        assert row.native_session == "native-session-1"
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        row.telemetry_offset = 0  # Simulate cursor replay; event keys still fence duplicates.
        assert ingest(db, settings, row) == 0
        records = list(db.scalars(select(Usage)))
        assert len(records) == 1 and records[0].input_tokens + records[0].output_tokens == 39
        assert records[0].run_id == queued["run_id"]
    engine.dispose()


def test_wrong_generation_rotation_and_symlink_are_partial_not_healthy(client, project, settings, tmp_path):
    engine, sessions, queued, directory = prepare(client, project, settings)
    path = directory / "events.jsonl"
    path.write_text(json.dumps({**entry(queued, 1, "turn.begin"), "session": "wrong"}) + "\n")
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert ingest(db, settings, row) == 0
        assert "generation" in row.telemetry_error
    path.write_text("")
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert ingest(db, settings, row) == 0
        assert "truncated" in row.telemetry_error
    path.unlink()
    target = tmp_path / "outside-events.jsonl"
    target.write_text(json.dumps(entry(queued, 1, "turn.begin")) + "\n")
    path.symlink_to(target)
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        ingest(db, settings, row, finished=True)
        assert "unavailable" in row.telemetry_error
    report = client.get(f"/api/projects/{project['id']}/usage?run_id={queued['run_id']}").json()
    assert report["partial_attempts"] == 1 and not report["available"]
    engine.dispose()


def test_existing_receiver_receipt_never_starts_another_session(settings, tmp_path):
    config = {
        "agensh_root": str(settings.agensh_root),
        "attempt_id": "a",
        "run_id": "r",
        "task_id": "t",
        "generation": "g",
    }
    (tmp_path / "receipt.json").write_text(json.dumps({**config, "state": "completed"}))
    with pytest.raises(FileExistsError):
        receive(config, tmp_path)
    assert not (tmp_path / "transcript.jsonl").exists()


def test_stale_generation_cannot_publish_or_change_task(client, project, settings):
    engine, sessions, queued, directory = prepare(client, project, settings)
    runner = Runner(settings)
    try:
        with sessions.begin() as db:
            with pytest.raises(Fenced):
                runner.assignment(db, queued["id"], "old-generation")
        with sessions() as db:
            assert db.get(Attempt, queued["id"]).status == "running"
    finally:
        runner.pool.shutdown()
        engine.dispose()


def test_factory_profile_keeps_core_default_options_and_uses_workspace_sandbox(settings, monkeypatch):
    monkeypatch.setenv("HARNESS_VERSION", "0.180.0")
    core = load_core(settings.agensh_root, "codex_default_contract", "core/agent/codex/acp.py")
    assert core.Adapter().session_options("/work")["modelProvider"] == "agensh"
    factory = adapter(settings.agensh_root, {"codex_binary": "codex"})
    assert factory.session_options("/work") == {
        "cwd": "/work",
        "approvalPolicy": "never",
        "sandbox": "workspace-write",
        "ephemeral": True,
    }


def test_model_and_cache_follow_the_confirmed_session_and_turn(settings, monkeypatch):
    monkeypatch.setenv("HARNESS_VERSION", "0.180.0")
    factory = adapter(settings.agensh_root, {"codex_binary": "codex"})
    factory.session_id = "one"
    sent = []
    factory.send = sent.append
    factory.observe_thread({"thread": {"id": "one"}, "model": "resolved-model"})

    def emit(turn, amount):
        factory.on_event(
            "thread/tokenUsage/updated",
            {
                "threadId": "one",
                "turnId": turn,
                "tokenUsage": {
                    "total": {
                        "inputTokens": 10 * amount,
                        "outputTokens": 5 * amount,
                        "cachedInputTokens": 3 * amount,
                        "reasoningOutputTokens": 2 * amount,
                        "cacheWriteInputTokens": amount,
                    }
                },
            },
        )

    emit("first", 1)
    factory.on_event("model/rerouted", {"threadId": "other", "turnId": "second", "toModel": "wrong"})
    emit("second", 2)
    factory.on_event("model/rerouted", {"threadId": "one", "turnId": "third", "toModel": "rerouted-model"})
    emit("third", 3)
    emit("third", 3)
    emit("fourth", 4)
    updates = [
        e["params"]["update"] for e in sent if e["params"]["update"].get("sessionUpdate") == "usage_update"
    ]
    assert [e["model"] for e in updates] == [
        "resolved-model",
        "resolved-model",
        "rerouted-model",
        "resolved-model",
    ]
    assert all(
        e["usage"]
        == dict(
            input_tokens=10,
            output_tokens=5,
            cached_input_tokens=3,
            cache_creation_input_tokens=1,
            reasoning_tokens=2,
        )
        for e in updates
    )


@pytest.mark.parametrize("phase", ["final_answer", None])
def test_only_completed_public_answer_reaches_the_planner(settings, phase):
    from agensh_factory.plan_protocol import parse_reply

    factory = adapter(settings.agensh_root, {"codex_binary": "codex"})
    factory.session_id, factory.prompt_active = "native", True
    sent = []
    factory.send = sent.append

    def emit(method, **values):
        factory.on_event(method, {"threadId": "native", "turnId": "now", **values})

    emit("turn/started", turn={"id": "now"})
    final = json.dumps(
        {
            "summary": "Friday",
            "steps": [{"title": "Export", "description": "Set Friday", "criteria": "Check schedule"}],
        }
    )
    for text, kind in [("[DECISION] Friday", "commentary"), (final, phase)]:
        emit("item/agentMessage/delta", delta=text)
        emit("item/completed", item=dict(type="agentMessage", text=text, phase=kind))
    for empty in ("", "  \n", None):
        emit("item/completed", item=dict(type="agentMessage", text=empty, phase=phase))
    for stale in [dict(threadId="wrong"), dict(turnId="old")]:
        emit("item/completed", item=dict(type="agentMessage", text="stale", phase=phase), **stale)
    emit("turn/completed", turn={"id": "now", "status": "completed"})
    answer = "".join(
        m["params"]["update"]["content"]["text"]
        for m in sent
        if m.get("method") == "session/update"
        and m["params"]["update"]["sessionUpdate"] == "agent_message_chunk"
    )
    assert answer == final
    assert parse_reply(answer, planning=True).steps[0].title == "Export"


def test_commentary_or_unconfirmed_stream_cannot_become_a_question(settings):
    factory = adapter(settings.agensh_root, {"codex_binary": "codex"})
    factory.session_id, factory.prompt_active = "native", True
    sent = []
    factory.send = sent.append
    factory.on_event("turn/started", {"threadId": "native", "turn": {"id": "test"}})
    value = '{"question":"is this a preview?"}'
    factory.on_event("item/agentMessage/delta", {"threadId": "native", "turnId": "test", "delta": value})
    factory.on_event(
        "item/completed",
        {
            "threadId": "native",
            "turnId": "test",
            "item": dict(type="agentMessage", phase="commentary", text=value),
        },
    )
    factory.on_event("turn/completed", {"threadId": "native", "turn": {"id": "test", "status": "completed"}})
    assert value not in str(sent)
