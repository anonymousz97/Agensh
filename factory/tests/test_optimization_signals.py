"""Tool signals are advisory and must not expose private inputs or outputs."""

from conftest import task
from sqlalchemy import select
from test_acp_integration import prepare
from test_agents import configure
from test_codex_telemetry import END, START, THREAD
from test_runs import create_run, dispatch_run
from test_session_ingestion import collect, event, read, write

from agensh_factory import codex_telemetry
from agensh_factory.models import Attempt, Usage

OPTIONS = {"no_progress_warning": True, "detect_repeated_actions": True}


def command(output="private output"):
    return {"type": "commandExecution", "command": "private input", "aggregatedOutput": output, "exitCode": 0}


def test_signals_require_real_repetition_and_reset_on_observed_edits():
    from agensh_factory.optimization import ToolWatch

    watch = ToolWatch(OPTIONS)
    for i in range(10):
        assert watch.observe(command(str(i))) == []
    assert watch.observe({"type": "fileChange", "status": "completed"}) == []
    assert watch.observe(command()) == [] and watch.observe(command()) == []
    assert watch.observe(command()) == ["repeated_action"]
    for _ in range(8):
        assert watch.observe(command()) == []
    assert watch.observe(command()) == ["no_file_change"]
    assert all(not watch.observe(command()) for _ in range(20))
    quiet = ToolWatch({})
    reviewer = ToolWatch({"permissions": "read-only", "no_progress_warning": True})
    for watcher in (reviewer, quiet):
        assert all(not watcher.observe(command()) for _ in range(20))


def test_direct_optimization_events_are_private_and_replay_safe(client, project, settings):
    from agensh_factory.optimization import ToolWatch

    assert configure(client, project, profiles={"main": OPTIONS}).is_success
    run = create_run(client, project, runtime="codex")
    queued = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    path = settings.data / "direct.log"
    call = {
        "type": "item.completed",
        "item": {
            "type": "command_execution",
            "command": "private input",
            "aggregated_output": "private output",
            "exit_code": 0,
        },
    }
    write(path, [THREAD, START, call, call])
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        row.status, row.generation = "running", "abc"
        watch = ToolWatch(row.agent_profile)
        codex_telemetry.ingest(db, row, path, watch=watch)
    write(path, [call] * 10)
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        codex_telemetry.ingest(db, row, path, watch=watch)
        assert not row.cancel_requested
    detail = read(client, project, queued)
    assert "private" not in str(detail)
    assert [e["status"] for e in detail["events"] if e["event"] == "codex.optimization.warning"] == [
        "no_file_change",
        "repeated_action",
    ]
    write(path, [END])
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert codex_telemetry.ingest(db, row, path, "completed", watch=watch)
        assert codex_telemetry.ingest(db, row, path, "completed", watch=watch)
        assert not row.telemetry_error and len(db.scalars(select(Usage)).all()) == 1


def test_acp_warning_is_a_valid_generation_event_without_new_usage(client, project, settings):
    assert configure(client, project, profiles={"main": OPTIONS}).is_success
    engine, sessions, a, directory = prepare(client, project, settings)
    try:
        path = directory / "events.jsonl"
        write(
            path,
            [
                event(a, 1, "session.begin"),
                event(a, 2, "turn.begin", turn=1),
                event(a, 3, "optimization.warning", status="repeated_action"),
            ],
        )
        assert collect(sessions, a, settings) == 3
        assert collect(sessions, a, settings) == 0
        result = read(client, project, a)
        assert result["coverage"] == "observed"
        assert result["events"][0]["status"] == "repeated_action"
        with sessions() as db:
            assert not db.scalar(select(Usage))
    finally:
        engine.dispose()
