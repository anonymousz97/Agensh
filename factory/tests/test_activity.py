"""Public projection contracts. No CLI substitution or access to a private session."""

import json
import os
import time

import pytest
from conftest import dispatch, task
from test_codex_telemetry import START, THREAD
from test_session_ingestion import write

from agensh_factory.acp_runtime import adapter
from agensh_factory.assignment import identity
from agensh_factory.models import Attempt


@pytest.fixture
def activity(settings, project, client):
    t = task(client, project)
    data = dispatch(client, project, t).json()
    key = data["id"]
    directory = settings.data / "attempts" / key
    directory.mkdir(parents=True)
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, key)
        row.runtime = "agensh"
        row.generation = "4" * 32
        row.native_session = "native-1"
        row.status = "running"
        row.started_at = time.time()
        row.lease_until = row.started_at + 90
        row.slot = 1
        config = identity(row)
    return directory, config, f"/api/projects/{project['id']}/tasks/{t['id']}/logs/{key}/activity"


def test_current_and_old_attempts_no_transcript_fallback(activity, client):
    directory, _, url = activity
    (directory / "acp").mkdir()
    (directory / "acp/transcript.jsonl").write_text("NEVER_DISPLAY")
    (directory / "agent.log").write_text("NEVER_DISPLAY")
    result = client.get(url)
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["items"] == [] and result.json()["state"] == "missing"
    assert "NEVER_DISPLAY" not in result.text
    (directory / "activity.json").write_text('{"items": [{"text": "NEVER_DISPLAY"}]}')
    assert client.get(url).json()["state"] == "unavailable"
    assert "NEVER_DISPLAY" not in client.get(url).text


def test_acp_activity_uses_only_public_completed_fields(client, activity, settings):
    from agensh_factory.activity import Recorder

    directory, config, url = activity
    recorder = Recorder(directory, config)
    acp = adapter(settings.agensh_root, {"codex_binary": "codex"}, activity=recorder)
    acp.session_id = "native-1"
    acp.prompt_active = True
    acp.turn_id = "turn-9"
    acp.send = lambda _: None

    def emit(method="item/completed", **payload):
        acp.on_event(method, {"threadId": "native-1", "turnId": "turn-9", **payload})

    public = dict(
        id="m", type="agentMessage", phase="commentary", text="Checking the input\nsecret=NEVER_DISPLAY"
    )
    emit(item=public, threadId="other")
    emit(item=public, turnId="previous")
    emit("item/reasoning/summaryTextDelta", delta="NEVER_DISPLAY")
    emit(item={"type": "reasoning", "summary": ["NEVER_DISPLAY"], "content": ["NEVER_DISPLAY"]})
    emit(item={**public, "phase": "unknown"})
    emit("item/agentMessage/delta", delta="NEVER_DISPLAY")
    assert client.get(url).json()["items"] == []
    emit(
        "turn/plan/updated",
        explanation="Avoid loading the entire repository",
        plan=[{"step": "Inspect", "status": "completed"}, {"step": "Verify", "status": "inProgress"}],
    )
    emit(item=public)
    emit(
        item=dict(
            type="commandExecution",
            id="tool-1",
            status="completed",
            exitCode=0,
            command="/bin/zsh -lc 'npm --prefix factory/web run build'",
            aggregatedOutput="\x1b[32mgreen\x1b[0m\nAuthorization: Bearer NEVER_DISPLAY\npassed\n",
        )
    )
    emit(
        item=dict(
            type="commandExecution",
            id="tool-2",
            status="failed",
            exitCode=1,
            command="cat .env",
            aggregatedOutput="NEVER_DISPLAY",
        )
    )
    emit(item=dict(type="fileChange", id="file-3", status="completed", changes=[{"diff": "NEVER_DISPLAY"}]))
    path = directory / "activity.json"
    assert not os.stat(path).st_mode & 0o077
    assert "NEVER_DISPLAY" not in path.read_text()
    data = client.get(url).json()
    assert "NEVER_DISPLAY" not in str(data) and "/bin/zsh" not in str(data)
    assert data["state"] == "available"
    assert [i["kind"] for i in data["items"]] == ["edit", "terminal", "terminal", "message", "plan"]
    _, hidden, shown, msg, plan = data["items"]
    assert plan["plan"][1] == {"step": "Verify", "status": "inProgress"}
    assert plan["text"].startswith("Avoid") and "Checking" in msg["text"]
    assert shown["exit_code"] == 0 and shown["output"] == "green\n[redacted]\npassed"
    assert hidden["output"] is None and hidden["exit_code"] == 1
    with client.app.state.sessions.begin() as db:
        db.get(Attempt, directory.name).generation = "5" * 32
    assert not client.get(url).json()["items"]


def test_direct_codex_projected_once_and_no_reasoning(client, activity):
    from agensh_factory.activity import Recorder
    from agensh_factory.codex_telemetry import ingest

    directory, config, url = activity
    path = directory / "agent.log"
    messages = [
        {"type": "reasoning", "text": "NEVER_DISPLAY"},
        {"id": "1", "type": "agent_message", "text": "A visible update"},
        {"id": "2", "type": "todo_list", "items": [{"text": "Check build", "completed": False}]},
        {
            "id": "3",
            "type": "command_execution",
            "command": "pytest -q",
            "aggregated_output": "2 passed\n",
            "exit_code": 0,
            "status": "completed",
        },
    ]
    write(path, [THREAD, START, *({"type": "item.completed", "item": i} for i in messages)])
    observer = Recorder(directory, config)
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, directory.name)
        row.runtime = "codex"
        row.native_session = None
        ingest(db, row, path, activity=observer)
        ingest(db, row, path, activity=observer)
    data = client.get(url).json()
    assert "NEVER_DISPLAY" not in str(data)
    assert [i["kind"] for i in data["items"]] == ["terminal", "plan", "message"]
    assert data["items"][0]["output"] == "2 passed"
    assert data["items"][1]["plan"][0]["status"] == "pending"


@pytest.mark.parametrize("phase", ["check-0", "setup-0", "baseline-setup-1"])
def test_running_check_tail_is_filtered_scoped_and_expires(client, activity, phase):
    directory, config, url = activity
    process = directory / "process.json"
    meta = dict(phase=phase, generation=config["generation"], started_at=time.time())
    process.write_text(json.dumps(meta))
    (directory / (phase + ".log")).write_text("public progress\nsecret=NEVER_DISPLAY\npartial NEVER_DISPLAY")
    value = client.get(url)
    assert (
        "NEVER_DISPLAY" not in value.text and value.json()["check"]["output"] == "public progress\n[redacted]"
    )
    for changed in ({"phase": "../agent"}, {"phase": "agent-acp"}, {"generation": "stale"}):
        process.write_text(json.dumps({**meta, **changed}))
        assert client.get(url).json()["check"] is None
    process.write_text(json.dumps(meta))
    with client.app.state.sessions.begin() as db:
        db.get(Attempt, directory.name).status = "review"
    assert client.get(url).json()["check"] is None


def test_public_fallback_plan_decisions_and_bounded_history(activity, client):
    from agensh_factory.activity import Recorder

    directory, config, url = activity
    writer = Recorder(directory, config)

    def post(text):
        writer.observe(
            "native-1", "item/completed", dict(item=dict(type="agentMessage", phase="commentary", text=text))
        )

    post("[PLAN]\n- Inspect requirements\n- Verify tests")
    for i in range(70):
        post("progress " + str(i))
    post("[DECISION] Use a stable file key so names stay out of URLs.")
    stored = client.get(url).json()
    assert stored["truncated"] and len(stored["items"]) <= 64
    assert stored["items"][0]["kind"] == "decision"
    plan = stored["items"][-1]
    assert plan["kind"] == "plan" and plan["plan"] == [
        {"step": "Inspect requirements", "status": "proposed"},
        {"step": "Verify tests", "status": "proposed"},
    ]
    assert all(a["seq"] > b["seq"] for a, b in zip(stored["items"], stored["items"][1:], strict=False))
    path = directory / "activity.json"
    old = json.loads(path.read_text())
    old["items"][0]["text"] = "api_key=NEVER_DISPLAY"
    path.write_text(json.dumps(old))
    assert "NEVER_DISPLAY" not in client.get(url).text


def test_projection_ignores_invalid_input_and_never_blocks_completion(activity, client):
    from agensh_factory.activity import Recorder

    directory, config, url = activity
    writer = Recorder(directory, config)
    for item in (
        [],
        None,
        {"type": "todo_list", "items": [None]},
        {"type": "agent_message", "text": []},
        {"type": "commandExecution", "id": "a", "status": "failed", "exitCode": {}},
    ):
        writer.observe("native-1", "item.completed", {"item": item})
    for text in [
        "cat .env",
        "npm run build && printenv",
        "python -c 'print(1)'",
        "pytest; cat .env",
        "make test | cat",
        "git config --list",
        "ssh host",
        "/bin/bash -lc 'pytest && cat .env'",
    ]:
        writer.observe(
            "native-1",
            "item.completed",
            dict(
                item=dict(
                    type="command_execution",
                    command=text,
                    status="failed",
                    exit_code=1,
                    aggregated_output="NEVER_DISPLAY",
                )
            ),
        )
    writer.observe(
        "native-1",
        "item.completed",
        dict(
            item=dict(
                type="command_execution",
                command="make test",
                status="completed",
                exit_code=0,
                aggregated_output="tests OK\nAPI_KEY=NEVER_DISPLAY\n",
            )
        ),
    )
    response = client.get(url)
    assert "NEVER_DISPLAY" not in response.text
    assert len(response.json()["items"]) == 9 and response.json()["items"][0]["program"] == "make"
    path = directory / "activity.json"
    path.unlink()
    path.mkdir()
    writer.observe(
        "native-1", "item.completed", dict(item=dict(type="agent_message", text="A visible update"))
    )
    assert client.get(url).json()["state"] == "unavailable"
