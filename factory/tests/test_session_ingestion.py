import json
import time

import pytest
from sqlalchemy import select
from test_acp_integration import entry, prepare

from agensh_factory.acp_telemetry import ingest
from agensh_factory.models import Attempt, Usage


def event(a, n, kind, **values):
    return entry(a, n, kind, **dict({"account": a["run_id"], "emitter": "a" * 32}, **values))


def write(path, events):
    with path.open("a") as file:
        for e in events:
            file.write(json.dumps(e) + "\n")


def collect(sessions, a, settings, finished=False):
    with sessions.begin() as db:
        return ingest(db, settings, db.get(Attempt, a["id"]), finished=finished)


def read(client, project, a):
    res = client.get(f"/api/projects/{project['id']}/attempts/{a['id']}/session")
    assert res.status_code == 200, res.text
    return res.json()


def test_turn_index_reconnect_activity_and_safe_timeline(client, project, settings):
    engine, sessions, a, directory = prepare(client, project, settings)
    try:
        f = directory / "events.jsonl"
        rows = [
            event(a, 1, "session.begin"),
            event(a, 2, "session.native", native_session="native"),
            event(a, 3, "turn.begin", turn=1),
            event(a, 4, "tool.begin", tool="shell", call="ignored secret", input="not-for-display"),
            event(a, 5, "tool.end", status="completed", tool="shell"),
        ]
        write(f, rows)
        (directory / "activity").touch()
        with sessions.begin() as db:
            row = db.get(Attempt, a["id"])
            row.heartbeat_at = time.time()
            assert ingest(db, settings, row) == 5
        info = read(client, project, a)
        assert info["activity_at"] > time.time() - 30
        assert info["state"] == "running" and info["coverage"] == "observed"
        assert info["turns"][0]["number"] == 1 and info["turns"][0]["tool_calls"] == 1
        assert "not-for-display" not in str(info) and "ignored secret" not in str(info)
        write(
            f,
            [
                rows[-1],
                event(a, 6, "session.native", native_session="native"),
                event(a, 7, "turn.end", turn=1, stop="end_turn"),
            ],
        )
        assert collect(sessions, a, settings) == 2
        assert read(client, project, a)["state"] == "idle"
        write(
            f,
            [
                event(a, 8, "turn.begin", turn=2),
                event(a, 9, "turn.end", turn=2, stop="cancelled"),
                event(a, 10, "session.end", reason="cancelled"),
            ],
        )
        assert collect(sessions, a, settings, True) == 3
        info = read(client, project, a)
        assert info["state"] == "stopped" and info["stop_reason"] == "cancelled"
        assert info["turn_count"] == 2 and info["turns"][0]["stop"] == "cancelled"
        assert info["event_count"] == 10 and info["generation"] == "generation-1"
        assert info["native_session"] == "native"
        assert collect(sessions, a, settings, True) == 0 and read(client, project, a) == info
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "change",
    [
        {"emitter": "b" * 32},
        {"account": "other"},
        {"native_session": "replaced"},
        {"seq": 1},
        {"seq": 5},
        {"seq": False},
    ],
)
def test_inconsistent_event_stream_is_partial_without_rebinding(client, project, settings, change):
    engine, sessions, a, directory = prepare(client, project, settings)
    try:
        f = directory / "events.jsonl"
        first = event(a, 1, "session.native", native_session="stable")
        write(f, [first])
        collect(sessions, a, settings)
        write(f, [{**first, "seq": 2, "at_ms": 2000000, **change}])
        collect(sessions, a, settings)
        info = read(client, project, a)
        assert info["native_session"] == "stable"
        assert info["coverage"] == "partial"
        assert info["turn_count"] is None
    finally:
        engine.dispose()


def test_copy_truncate_rewrite_and_split_line_keep_cursor(client, project, settings):
    engine, sessions, a, directory = prepare(client, project, settings)
    try:
        f = directory / "events.jsonl"
        first = event(a, 1, "session.begin")
        write(f, [first])
        text = json.dumps(
            event(a, 2, "model.usage", usage=dict(input_tokens=100, output_tokens=10, cached_input_tokens=50))
        )
        with f.open("a") as stream:
            stream.write(text[:20])
        assert collect(sessions, a, settings) == 1
        with f.open("a") as stream:
            stream.write(text[20:] + "\n")
        assert collect(sessions, a, settings) == 1
        old = f.stat().st_ino
        f.write_text(json.dumps({**first, "at_ms": 1111111}) + "\n" + text + "\n" + text + "\n")
        assert f.stat().st_ino == old
        assert collect(sessions, a, settings) == 0
        info = read(client, project, a)
        assert info["coverage"] == "partial"
        with sessions() as db:
            assert len(list(db.scalars(select(Usage)))) == 1
    finally:
        engine.dispose()


def test_wrong_scope_hidden_and_absent_feed_never_measures_zero(client, project, settings, repository):
    engine, sessions, a, directory = prepare(client, project, settings)
    try:
        other = client.post("/api/projects", json={"name": "private", "repository": str(repository)}).json()
        assert client.get(f"/api/projects/{other['id']}/attempts/{a['id']}/session").status_code == 409
        assert collect(sessions, a, settings, True) == 0
        info = read(client, project, a)
        assert info["coverage"] == "unknown" and info["turn_count"] is None
        assert info["event_count"] is None and info["state"] == "unknown"
    finally:
        engine.dispose()


def test_archive_index_uses_only_confirmed_events_and_never_debits_twice(client, project, settings):
    from sqlalchemy import delete

    from agensh_factory.acp_telemetry import index_archive
    from agensh_factory.models import SessionTrace, SessionTurn

    engine, sessions, a, directory = prepare(client, project, settings)
    try:
        f = directory / "events.jsonl"
        write(
            f,
            [
                event(a, 1, "session.begin"),
                event(a, 2, "turn.begin", turn=1),
                event(
                    a, 3, "model.usage", usage=dict(input_tokens=7, output_tokens=1, cached_input_tokens=0)
                ),
                event(a, 4, "turn.end", turn=1, stop="end_turn"),
                event(a, 5, "session.end", reason="completed"),
            ],
        )
        assert collect(sessions, a, settings, True) == 5
        with sessions.begin() as db:
            db.execute(delete(SessionTurn))
            db.execute(delete(SessionTrace))
        with sessions.begin() as db, pytest.raises(ValueError, match="terminal"):
            index_archive(db, settings, a["id"])
        with sessions.begin() as db:
            db.get(Attempt, a["id"]).status = "review"
            assert index_archive(db, settings, a["id"]) == 5
            assert index_archive(db, settings, a["id"]) == 0
        assert read(client, project, a)["turn_count"] == 1
        with sessions.begin() as db:
            assert len(list(db.scalars(select(Usage)))) == 1
            db.execute(delete(SessionTurn))
            db.execute(delete(SessionTrace))
        write(
            f,
            [
                event(
                    a, 6, "model.usage", usage=dict(input_tokens=700, output_tokens=8, cached_input_tokens=0)
                )
            ],
        )
        with sessions.begin() as db, pytest.raises(ValueError):
            index_archive(db, settings, a["id"])
        with sessions() as db:
            assert not db.get(SessionTrace, a["id"])
            assert len(list(db.scalars(select(Usage)))) == 1
    finally:
        engine.dispose()
