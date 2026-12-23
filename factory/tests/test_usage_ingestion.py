import json
from pathlib import Path
from runpy import run_path

import pytest
from sqlalchemy import select

from agensh_factory.models import Usage
from agensh_factory.telemetry import import_ledger, usage_report

METER = run_path(str(Path(__file__).parents[2] / "core/proxy/usage_meter.py"))


def test_replay_incomplete_line_rollback_and_rotation(client, project, tmp_path):
    from agensh_factory.models import UsageFeed

    sessions = client.app.state.sessions
    pid = project["id"]
    path = tmp_path / "worker.jsonl"
    first = {
        "agent": "a",
        "ts": 1700000000,
        "model": "example",
        "usage": {"input_tokens": 30, "output_tokens": 7},
    }
    line = json.dumps(first)
    path.write_text(line + "\n" + line[:20])
    with pytest.raises(RuntimeError), sessions.begin() as db:
        assert import_ledger(db, pid, path, "worker") == 1
        raise RuntimeError("rolled back")
    with sessions.begin() as db:
        assert not db.scalar(select(Usage))
        assert import_ledger(db, pid, path, "worker") == 1
        cursor = db.get(UsageFeed, (pid, "worker"))
        assert cursor.state == "partial" and cursor.offset == len(line) + 1
    with path.open("a") as f:
        f.write(line[20:] + "\n")
    with sessions.begin() as db:
        assert import_ledger(db, pid, path, "worker") == 1
        assert import_ledger(db, pid, path, "worker") == 0
        assert db.get(UsageFeed, (pid, "worker")).state == "ready"
        assert [row.source_position for row in db.scalars(select(Usage).order_by(Usage.source_position))] == [
            0,
            len(line) + 1,
        ]
    path.write_text((line.replace("example", "changed") + "\n") * 2)
    with sessions.begin() as db:
        assert import_ledger(db, pid, path, "worker") == 0
        assert db.get(UsageFeed, (pid, "worker")).state == "rotated"
        assert usage_report(db, pid)["budget_tokens"] == 74
    path.unlink()
    with sessions.begin() as db:
        assert import_ledger(db, pid, path, "missing") == 0
        assert db.get(UsageFeed, (pid, "missing")).state == "unavailable"


def test_provider_formats_snapshot_and_cache_are_not_counted_twice(client, project, tmp_path):
    from agensh_factory.ledger import observe_snapshot
    from agensh_factory.models import UsageFeed

    path = tmp_path / "usage.jsonl"
    meter = METER["UsageLedger"](str(path))
    responses = METER["normalize_usage"](
        "/v1/responses",
        {
            "input_tokens": 20,
            "output_tokens": 5,
            "input_tokens_details": {"cached_tokens": 10},
            "output_tokens_details": {"reasoning_tokens": 2},
        },
    )
    chat = METER["normalize_usage"](
        "/v1/chat/completions",
        {"prompt_tokens": 10, "completion_tokens": 3, "prompt_tokens_details": {"cached_tokens": 4}},
    )
    messages = METER["normalize_usage"](
        "/v1/messages",
        {
            "input_tokens": 5,
            "output_tokens": 3,
            "cache_read_input_tokens": 7,
            "cache_creation_input_tokens": 4,
        },
    )
    for api, usage in (("responses", responses), ("chat", chat), ("messages", messages)):
        meter.record("worker", "/v1/" + api, 200, "test", usage)
    meter.record("worker", "/v1/chat", 502, "test", None)
    meter.record("final-evaluation", "/raw-final/messages", 200, "test", messages)
    key = "old-ledger"
    pid = project["id"]
    with client.app.state.sessions.begin() as db:
        snap = observe_snapshot(db, pid, key, meter.snapshot())
        assert snap["team_tokens"] == meter.budget_tokens() == 57
        assert db.scalar(select(Usage)) is None
        assert import_ledger(db, pid, path, key) == 5
        assert observe_snapshot(db, pid, key, meter.snapshot())["state"] == "matched"
        assert import_ledger(db, pid, path, key) == 0
        rows = list(db.scalars(select(Usage).order_by(Usage.source_position)))
        assert rows[0].reasoning_tokens == 2 and rows[2].cache_creation_tokens == 4
        assert rows[0].raw_usage["input_tokens"] == 20
        report = usage_report(db, pid)
        assert report["budget_tokens"] == 57 and report["cached_tokens"] == 28
        assert report["missing_usage"] == 1 and report["requests"] == 5
        assert report["input_tokens"] + report["output_tokens"] == 76
        assert observe_snapshot(db, pid, key, {"agents": {}})["state"] == "reset"
        assert db.get(UsageFeed, (pid, key)).snapshot["state"] == "reset"
        assert usage_report(db, pid)["budget_tokens"] == 57


def test_missing_and_malformed_are_unknown_and_request_payload_is_not_stored(client, project, tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text(
        "broken\n"
        + json.dumps(
            {"agent": "worker", "usage": {"input_tokens": True, "password": "PRIVATE", "output_tokens": 3}}
        )
        + "\n"
        + json.dumps({"usage": {"input_tokens": 2, "cached_input_tokens": 3, "output_tokens": 3}})
        + "\n"
    )
    with client.app.state.sessions.begin() as db:
        assert import_ledger(db, project["id"], path, "bad") == 3
        result = usage_report(db, project["id"])
        assert not result["available"] and result["missing_usage"] == 3
        for row in db.scalars(select(Usage)):
            assert row.input_tokens is None and "PRIVATE" not in str(row.raw_usage)
