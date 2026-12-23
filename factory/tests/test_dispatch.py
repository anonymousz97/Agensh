"""A server-bound ACP prompt needs both a matching file receipt and a live runner grant."""

import io
import json
from types import SimpleNamespace

import pytest

from agensh_factory import acp_dispatch as transport
from agensh_factory.acp_worker import receive
from agensh_factory.assignment import identity
from agensh_factory.execution import Unconfirmed


@pytest.fixture
def envelope(settings, monkeypatch):
    row = SimpleNamespace(
        id="1" * 32,
        project_id="2" * 32,
        task_id="3" * 32,
        run_id="4" * 32,
        generation="5" * 32,
        request_version=3,
        slot=2,
        native_session="native",
        cancel_requested=False,
    )
    parent = settings.data / "attempts" / row.id
    directory = parent / "acp"
    directory.mkdir(parents=True)
    (parent / "work").mkdir()
    monkeypatch.chdir(parent / "work")
    (parent / "execution.receipt").write_text(json.dumps(identity(row)))
    return row, directory


def test_manifest_seals_the_prompt_and_runtime(envelope):
    row, directory = envelope
    path = directory / "assignment.json"
    path.write_text(json.dumps({**identity(row), "prompt": "small fix"}))
    digest = transport.digest(path.read_bytes())
    assert transport.manifest(path, digest)["prompt"] == "small fix"
    path.write_text(json.dumps({**identity(row), "prompt": "unrelated"}))
    with pytest.raises(ValueError):
        transport.manifest(path, digest)
    path.unlink()
    path.symlink_to(directory.parent / "execution.receipt")
    with pytest.raises((ValueError, OSError)):
        transport.manifest(path, digest)


@pytest.mark.parametrize(
    "key", ["generation", "task_id", "project_id", "run_id", "request_version", "command_id", "slot"]
)
def test_wrong_authority_is_rejected_before_loading_harness(envelope, key):
    row, directory = envelope
    wrong = 8 if key in {"slot", "request_version"} else "f" * 32
    with pytest.raises(ValueError):
        receive({**identity(row), key: wrong}, directory)
    assert not (directory / "receipt.json").exists()


def test_lost_parent_and_wrong_grant_cannot_prompt(envelope):
    row, _ = envelope
    for message in ("", "invalid\n", json.dumps({**identity(row), "generation": "b" * 32})):
        with pytest.raises(ValueError):
            transport.read_grant(io.StringIO(message), identity(row), "native")


def test_grant_and_completion_are_bound_to_the_native_session(envelope):
    row, directory = envelope
    receipt = directory / "receipt.json"
    output = io.BytesIO()
    assert not transport.grant(directory, row, output)
    started = dict(identity(row), state="running", native_session="native")
    receipt.write_text(json.dumps(started))
    row.cancel_requested = True
    assert not transport.grant(directory, row, output)
    row.cancel_requested = False
    assert transport.grant(directory, row, output)
    transport.read_grant(io.StringIO(output.getvalue().decode()), identity(row), "native")
    with pytest.raises(Unconfirmed):
        transport.confirmed(directory, row)
    completed = dict(started, state="completed", telemetry_write_failures=0)
    receipt.write_text(json.dumps(completed))
    assert transport.confirmed(directory, row)
    for key, value in dict(slot=True, native_session="wrong", generation="stale", project_id="x").items():
        receipt.write_text(json.dumps({**completed, key: value}))
        with pytest.raises(Unconfirmed):
            transport.confirmed(directory, row)
    receipt.unlink()
    with pytest.raises(Unconfirmed):
        transport.confirmed(directory, row)


def test_summary_stays_inside_the_validated_completion(envelope):
    row, directory = envelope
    completed = dict(
        identity(row),
        state="completed",
        native_session="native",
        telemetry_write_failures=0,
        summary="Đã kiểm thử🧪" * 250,
    )
    (directory / "receipt.json").write_text(json.dumps(completed))
    assert transport.confirmed(directory, row)["summary"] == completed["summary"]
    (directory / "receipt.json").write_text(json.dumps({**completed, "native_session": "other"}))
    with pytest.raises(Unconfirmed):
        transport.confirmed(directory, row)
