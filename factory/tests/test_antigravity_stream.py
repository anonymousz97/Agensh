"""Recorded wire shapes, with synthetic public data only. No native CLI is substituted."""

import json
import time

import pytest
from conftest import task
from sqlalchemy import select
from test_antigravity import agy_worker  # noqa: F401
from test_runs import create_run, dispatch_run
from test_session_ingestion import read, write

from agensh_factory.activity import Recorder
from agensh_factory.antigravity_stream import ingest, normalized
from agensh_factory.assignment import identity
from agensh_factory.models import Attempt, Usage
from agensh_factory.runner import Runner

SESSION = "0199a213-81c0-7800-8aa1-bbab2a035a53"
COUNTERS = dict(
    input_tokens=2375, output_tokens=130, thinking_tokens=20, cache_read_tokens=10223, total_tokens=2505
)


def step(number, kind="agent_response", state="DONE", **extra):
    return dict(
        event="step_update",
        step_update=dict(conversation_id=SESSION, step_type=kind, state=state, step_index=number, **extra),
    )


def result(**extra):
    fields = dict(
        conversation_id=SESSION, num_turns=1, status="SUCCESS", usage=COUNTERS, response="Public result"
    )
    return dict(event="result", result={**fields, **extra})


@pytest.fixture
def execution(settings, project, client, request, tmp_path):
    runner = request.getfixturevalue("agy_worker")
    run = create_run(client, project, runtime="antigravity", mgy_profile="work", model="gemini-low")
    queued = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    path = settings.data / "attempts" / queued["id"] / "agent.log"
    path.parent.mkdir(parents=True)
    workspace = str(tmp_path / "checkout")
    with runner.sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        row.workspace, row.generation, row.status, row.heartbeat_at = (
            workspace,
            "a" * 32,
            "running",
            time.time(),
        )
        row.slot = 1
        activity = Recorder(path.parent, identity(row))
    init = dict(
        event="init",
        conversation_id=SESSION,
        init=dict(model=run["model"], cwd=workspace, permission_mode="request-review"),
    )
    return runner.sessions, queued, path, init, activity


def test_single_turn_live_usage_final_total_and_safe_activity(execution, client, project):
    sessions, queued, log, init, activity = execution
    private = "private detail"
    done = step(1, usage=COUNTERS, thought_delta=private)
    write(
        log,
        [
            init,
            step(0, "user_input"),
            step(1, state="ACTIVE", text_delta=private),
            done,
            done,
            step(2, "tool", "ACTIVE", tool_name="edit_file"),
            step(2, "tool", "ACTIVE", tool_name="edit_file"),
            step(2, "tool", tool_name="edit_file", tool_info={"parameters": private, "output": private}),
        ],
    )
    with log.open("a") as stream:
        stream.write('{"event":')
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        ingest(db, row, log, activity=activity)
        ingest(db, row, log, activity=activity)
        [charge] = db.scalars(select(Usage))
        assert (charge.input_tokens, charge.cached_tokens, charge.output_tokens) == (12598, 10223, 130)
        assert (charge.provider, charge.model, charge.reasoning_tokens) == ("antigravity", "gemini-low", 20)
        assert (charge.run_id, charge.generation) == (row.run_id, row.generation)
    assert read(client, project, queued)["state"] == "running"
    with log.open("a") as stream:
        stream.write(json.dumps(result())[len('{"event":') :] + "\n")
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert Runner.capture_usage(db, row, log, reason="completed", activity=activity)
        assert Runner.capture_usage(db, row, log, reason="completed")
        assert len(list(db.scalars(select(Usage)))) == 1
    view = read(client, project, queued)
    assert view["state"] == "stopped" and view["coverage"] == "observed"
    assert view["turns"][0]["tool_calls"] == 1 and view["native_session"] == SESSION
    assert all(e["event"].startswith("antigravity.") for e in view["events"])
    assert private not in str(view)
    tool = next(e for e in view["events"] if e["event"] == "antigravity.tool.end")
    assert (tool["kind"], tool["status"]) == ("edit_file", "completed")
    files = [f.read_text() for f in log.parent.glob("*.json")]
    assert "Public result" in str(files) and private not in str(files) and '"edit"' in str(files)


def test_cumulative_total_charges_only_unseen_remainder(execution):
    sessions, queued, log, init, _ = execution
    total = {key: value * 2 for key, value in COUNTERS.items()}
    write(log, [init, step(1, usage=COUNTERS), result(usage=total)])
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert ingest(db, row, log, reason="completed")
        charges = list(db.scalars(select(Usage)))
        assert sum(c.input_tokens + c.output_tokens for c in charges) == 2 * 12728


@pytest.mark.parametrize(
    "case",
    [
        "rebind",
        "wrong_model",
        "other_checkout",
        "failed",
        "duplicate",
        "incomplete",
        "truncated",
        "bad_turn",
        "unexpected_permission",
        "corrupt",
    ],
)
def test_inconsistent_transcript_never_authorizes_delivery(case, execution):
    sessions, queued, log, init, _ = execution
    if case == "wrong_model":
        init["init"]["model"] = "other"
    if case == "unexpected_permission":
        init["init"]["permission_mode"] = "always-proceed"
    if case == "other_checkout":
        init["init"]["cwd"] += "/other"
    write(log, [init, step(1, usage=COUNTERS)])
    with sessions.begin() as db:
        ingest(db, db.get(Attempt, queued["id"]), log)
    if case == "truncated":
        log.write_text("")
    if case == "corrupt":
        with log.open("a") as stream:
            stream.write("malformed\n")
    outcomes = {
        "failed": [result(status="ERROR", error="private detail")],
        "duplicate": [result(), result()],
        "incomplete": [],
        "bad_turn": [result(num_turns=2)],
        "rebind": [result(conversation_id="unrelated")],
    }
    write(log, outcomes.get(case, [result()]))
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert not ingest(db, row, log, reason="completed")
        assert row.telemetry_error and "private detail" not in row.telemetry_error
        assert len([c for c in db.scalars(select(Usage)) if c.input_tokens is not None]) <= 1


def test_interrupted_usage_is_partial_and_missing_cache_stays_unknown(execution):
    sessions, queued, log, init, _ = execution
    partial = dict(input_tokens=100, output_tokens=5)
    assert normalized(partial) == partial
    for bad in (
        None,
        {},
        {**partial, "cache_read_tokens": -1},
        {**partial, "thinking_tokens": 6},
        {**partial, "input_tokens": True},
        {**partial, "total_tokens": 124},
    ):
        assert normalized(bad) is None
    write(log, [init, step(1, usage=partial)])
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert not ingest(db, row, log, reason="interrupted")
        assert not ingest(db, row, log, reason="interrupted")
        usage = list(db.scalars(select(Usage)))
        assert len(usage) == 2 and {u.input_tokens for u in usage} == {100, None}
