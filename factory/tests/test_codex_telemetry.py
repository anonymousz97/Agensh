"""Parser and crash-boundary checks for the direct CLI's JSONL output. No executable substitution."""

import json
import time

import pytest
from conftest import task
from sqlalchemy import select
from test_runs import create_run, dispatch_run
from test_session_ingestion import read, write

from agensh_factory.models import Attempt, Usage
from agensh_factory.runner import Runner

THREAD = {"type": "thread.started", "thread_id": "0199a213-81c0-7800-8aa1-bbab2a035a53"}
START = {"type": "turn.started"}
END = {
    "type": "turn.completed",
    "usage": dict(
        input_tokens=101,
        cached_input_tokens=70,
        cache_write_input_tokens=7,
        output_tokens=19,
        reasoning_output_tokens=14,
    ),
}


@pytest.fixture
def execution(client, project, settings):
    run = create_run(client, project, runtime="codex")
    queued = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    sessions = client.app.state.sessions
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        row.generation, row.status, row.heartbeat_at = "generation-1", "running", time.time()
    path = settings.data / "attempts" / queued["id"] / "agent.log"
    path.parent.mkdir(parents=True)
    return sessions, queued, path


def test_direct_trace_uses_only_receipted_events_and_replays_once(execution, client, project):
    from agensh_factory.codex_telemetry import ingest

    sessions, queued, log = execution
    command = {"type": "command_execution", "command": "private input", "output": "private output"}
    write(log, [THREAD, START, {"type": "item.started", "item": command}])
    with log.open("a") as stream:
        stream.write('{"type":"item.completed","item":')
    with pytest.raises(RuntimeError):
        with sessions.begin() as db:
            ingest(db, db.get(Attempt, queued["id"]), log)
            raise RuntimeError("Lost transaction")
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert row.telemetry_offset == 0
        ingest(db, row, log)
        ingest(db, row, log)
    live = read(client, project, queued)
    assert live["native_session"] == THREAD["thread_id"] and live["state"] == "running"
    assert live["event_count"] == 3 and live["turns"][0]["tool_calls"] == 1
    with log.open("a") as stream:
        stream.write(json.dumps(command) + "}\n")
    write(
        log, [{"type": "item.completed", "item": {"type": "agent_message", "text": "private summary"}}, END]
    )
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert Runner.capture_usage(db, row, log, reason="completed")
    final = read(client, project, queued)
    assert final["state"] == "stopped" and final["coverage"] == "observed"
    assert final["event_count"] == 6 and all(e["event"].startswith("codex.") for e in final["events"])
    assert final["turns"][0]["stop"] == "completed" and final["turns"][0]["ended_at"]
    assert "private" not in str(final) and final["activity_at"]
    with sessions.begin() as db:
        Runner.capture_usage(db, db.get(Attempt, queued["id"]), log)
        [usage] = db.scalars(select(Usage))
        assert usage.input_tokens + usage.output_tokens == 120
        assert (usage.cached_tokens, usage.cache_creation_tokens, usage.reasoning_tokens) == (70, 7, 14)
    assert read(client, project, queued) == final


@pytest.mark.parametrize("failure", ["rewrite", "rebind", "failed", "interrupted"])
def test_direct_bad_or_incomplete_session_cannot_confirm_success(execution, client, project, failure):
    from agensh_factory.codex_telemetry import ingest

    sessions, queued, log = execution
    write(log, [THREAD, START])
    with sessions.begin() as db:
        ingest(db, db.get(Attempt, queued["id"]), log)
    reason = "completed"
    if failure == "rewrite":
        log.write_text("")
        write(log, [{**THREAD, "thread_id": "replaced"}, START, END])
    if failure == "rebind":
        write(log, [{**THREAD, "thread_id": "replaced"}, END])
    if failure == "failed":
        write(log, [{"type": "turn.failed", "error": {"message": "never share me"}}])
    if failure == "interrupted":
        reason = "interrupted"
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert not Runner.capture_usage(db, row, log, reason=reason)
        assert row.telemetry_error
    info = read(client, project, queued)
    assert info["native_session"] == THREAD["thread_id"]
    assert info["coverage"] == "partial" and "never share me" not in str(info)
    with sessions.begin() as db:
        [usage] = db.scalars(select(Usage))
        assert usage.input_tokens is None


def test_duplicate_direct_turn_never_debits_twice(execution):
    sessions, queued, log = execution
    write(log, [THREAD, START, END, END])
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert not Runner.capture_usage(db, row, log, reason="completed")
        [usage] = db.scalars(select(Usage))
        assert usage.input_tokens == 101 and usage.output_tokens == 19
        assert row.telemetry_error
