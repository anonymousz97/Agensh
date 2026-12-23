"""Archive evidence while reconciling stopped workers, never resume an interrupted turn."""

import json
import time

import pytest
from conftest import task
from sqlalchemy import select
from test_runs import create_run, dispatch_run

from agensh_factory.assignment import identity
from agensh_factory.domain import Rejected
from agensh_factory.leases import claim, fence
from agensh_factory.models import Artifact, Attempt, Event, Task, Usage
from agensh_factory.recovery import recover_attempt


@pytest.fixture
def interrupted(client, project, settings):
    run = create_run(client, project, runtime="agensh")
    item = task(client, project)
    queued = dispatch_run(client, project, run, item).json()
    sessions = client.app.state.sessions
    directory = settings.data / "attempts" / queued["id"]
    acp = directory / "acp"
    acp.mkdir(parents=True)
    with sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        assert claim(db, row, 1)
        fields = identity(row)
        (directory / "execution.receipt").write_text(json.dumps(fields))
        row.received_at = time.time()
        row.native_session = "same-session"
        (acp / "receipt.json").write_text(
            json.dumps(
                {
                    **fields,
                    "state": "completed",
                    "native_session": row.native_session,
                    "telemetry_write_failures": 0,
                    "summary": "Unreviewed summary",
                }
            )
        )
        feed = [
            ("session.native", {"native_session": row.native_session}),
            (
                "model.usage",
                {
                    "model": "sample",
                    "usage": {"input_tokens": 15, "output_tokens": 4, "cached_input_tokens": 10},
                },
            ),
            ("session.end", {"reason": "completed"}),
        ]
        (acp / "events.jsonl").write_text(
            "".join(
                json.dumps(
                    {
                        "agent": row.id,
                        "session": row.generation,
                        "at_ms": int(time.time() * 1000),
                        "seq": index,
                        "event": event,
                        **detail,
                    }
                )
                + "\n"
                for index, (event, detail) in enumerate(feed, 1)
            )
        )
        fence(db, row, "Runner restarted")
    return sessions, directory, fields


def test_capture_interrupted_generation_once(interrupted, settings):
    sessions, directory, fields = interrupted
    with sessions.begin() as db:
        recover_attempt(db, settings, directory.name, "Confirmed worker and receiver stopped", True)
    with sessions.begin() as db:
        row = db.get(Attempt, directory.name)
        assert row.status == "failed" and row.slot is None
        assert db.get(Task, row.task_id).status == "failed"
        [usage] = list(db.scalars(select(Usage)))
        assert usage.generation == fields["generation"] and usage.input_tokens + usage.output_tokens == 19
        [artifact] = list(db.scalars(select(Artifact)))
        assert artifact.kind == "agent" and artifact.text == "Unreviewed summary"
        [event] = db.scalars(select(Event).where(Event.kind == "attempt.recovered")).all()
        assert event.detail["generation"] == row.generation and event.detail["receiver"] == "completed"
        assert event.detail["events_imported"] == 3 and event.detail["slot"] == 1
        with pytest.raises(Rejected):
            recover_attempt(db, settings, row.id, "Cannot release this slot twice", True)
        assert len(db.scalars(select(Usage)).all()) == 1


@pytest.mark.parametrize("file", ["execution.receipt", "acp/receipt.json", "process.json"])
def test_wrong_or_damaged_generation_cannot_release_slot(interrupted, settings, file):
    sessions, directory, fields = interrupted
    (directory / file).write_text(json.dumps({**fields, "generation": "a" * 32, "pid": 9999999}))
    with pytest.raises(Rejected), sessions.begin() as db:
        recover_attempt(db, settings, directory.name, "Inspection requested", True)
    with sessions() as db:
        row = db.get(Attempt, directory.name)
        assert row.slot == 1 and row.status == "unknown"
        assert not list(db.scalars(select(Usage)))


def test_corrupt_process_metadata_and_symlink_are_refused(interrupted, settings, tmp_path):
    sessions, directory, fields = interrupted
    path = directory / "process.json"
    path.write_text("{")
    with pytest.raises(Rejected), sessions.begin() as db:
        recover_attempt(db, settings, directory.name, "Inspect corrupt receipt", True)
    path.unlink()
    external = tmp_path / "outside"
    external.write_text(json.dumps({"pid": 999999, "generation": fields["generation"]}))
    path.symlink_to(external)
    with pytest.raises(Rejected), sessions.begin() as db:
        recover_attempt(db, settings, directory.name, "Ignore symlink", True)


def test_missing_native_receipt_marks_usage_partial(interrupted, settings):
    sessions, directory, fields = interrupted
    (directory / "acp" / "receipt.json").unlink()
    with sessions.begin() as db:
        recover_attempt(db, settings, directory.name, "Confirmed state token=private-canary", True)
    with sessions() as db:
        row = db.get(Attempt, directory.name)
        assert row.telemetry_error and row.status == "failed"
        event = db.scalar(select(Event).where(Event.kind == "attempt.recovered"))
        assert "private-canary" not in str(event.detail) and "private-canary" not in row.error


def test_wrong_native_session_stays_fenced(interrupted, settings):
    sessions, directory, fields = interrupted
    path = directory / "acp" / "receipt.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "native_session": "other-session"}))
    with pytest.raises(Rejected), sessions.begin() as db:
        recover_attempt(db, settings, directory.name, "Wrong native session", True)
