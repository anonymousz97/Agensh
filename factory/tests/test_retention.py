"""Offline log retention is explicit, bounded to one project, and replay safe."""

import os
import time

import pytest
from conftest import task
from process_host import Host
from sqlalchemy import select
from test_restore import command, seed

from agensh_factory.db import connect
from agensh_factory.domain import Rejected
from agensh_factory.models import Artifact, Attempt, Delivery, Event, Run


def old_file(path, content="raw"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    past = time.time() - 40 * 86400
    os.utime(path, (past, past))
    return path


def test_cli_preview_apply_and_expire(settings, repository):
    host = Host(settings)
    pid, done, pending, _ = seed(settings, repository)
    root = settings.data / "attempts" / done
    logs = [
        old_file(root / name)
        for name in (
            "agent-acp.log",
            "agent.log",
            "activity.json",
            "check-0.log",
            "base-check-3.log",
            "acp/events.jsonl",
            "acp/transcript.jsonl",
            "acp/adapter.log",
            "acp/activity",
            "acp/assignment.json",
        )
    ]
    keep = [
        old_file(settings.data / "attempts" / pending / "agent.log"),
        old_file(root / "work" / "private.patch"),
        old_file(root / "check-new.log"),
        old_file(root / "acp" / "receipt.json"),
        root / "process.json",
        root / "execution.receipt",
        settings.data / "projects" / pid / "repository.git" / "HEAD",
    ]
    recent = root / "check-8.log"
    recent.write_text("recent")
    keep.append(recent)
    before = [p.read_bytes() for p in keep]
    engine, sessions = connect(settings.database_url)
    args = ("retention", "--project-id", pid, "--older-than-days", "30")
    try:
        with sessions.begin() as db:
            past = time.time() - 40 * 86400
            db.get(Attempt, done).ended_at = past
            item = db.scalar(select(Artifact).where(Artifact.attempt_id == done))
            item.captured_at = past
            digest = item.digest
        report = command(host, *args)
        assert "preview" in report and done in report and pending not in report and "raw" not in report
        assert all(p.exists() for p in logs)
        with sessions() as db:
            assert not db.scalar(select(Event).where(Event.kind.like("retention.%")))
        command(host, *args, "--apply")
        assert not any(p.exists() for p in logs)
        with sessions() as db:
            assert db.scalar(select(Artifact)).text
            event = db.scalar(select(Event).where(Event.kind == "retention.applied"))
            assert event.attempt_id == done and event.detail["files"] == len(logs)
        command(host, *args, "--apply", "--expire-excerpts")
        command(host, *args, "--apply", "--expire-excerpts")
        assert before == [p.read_bytes() for p in keep]
        with sessions() as db:
            item = db.scalar(select(Artifact))
            assert item.text is None and item.expired_at and item.digest == digest
            assert len(list(db.scalars(select(Event).where(Event.kind == "retention.applied")))) == 2
    finally:
        engine.dispose()


def test_retention_refuses_active_recent_and_other_scopes(client, project, settings, repository):
    from agensh_factory.retention import prune

    sessions = client.app.state.sessions
    other = client.post(
        "/api/projects", json={"name": "Second", "repository": str(repository), "checks": [["true"]]}
    ).json()
    old = time.time() - 50 * 86400
    pid = project["id"]

    def create(*, scope=project, status="failed", run=None, ended=old, slot=None):
        tid = task(client, scope)["id"]
        with sessions.begin() as db:
            row = Attempt(
                project_id=scope["id"],
                task_id=tid,
                runtime="checks",
                ended_at=ended,
                status=status,
                idempotency_key="test",
                run_id=run,
                slot=slot,
            )
            db.add(row)
            db.flush()
            return old_file(settings.data / "attempts" / row.id / "agent.log")

    def new_run(state):
        with sessions.begin() as db:
            row = Run(
                project_id=pid, name=state, state=state, desired_state=state, runtime="checks", checks=[]
            )
            db.add(row)
            db.flush()
            return row.id

    stopped = new_run("stopped")
    unsafe = [create(scope=other), create(ended=None), create(ended=time.time()), create(slot=1)]
    unsafe += [create(status=s) for s in ("queued", "running", "review", "accepting", "unknown")]
    unsafe += [
        create(run=new_run(s)) for s in ("preparing", "running", "paused", "stopping", "failed", "unknown")
    ]
    unsafe.append(create(run=stopped))
    with sessions.begin() as db:
        db.add(
            Delivery(
                attempt_id=unsafe[-1].parent.name,
                project_id=pid,
                run_id=stopped,
                generation="gen",
                base_sha="a" * 40,
                head_sha="b" * 40,
                state="integrating",
                locked_project=pid,
            )
        )
    eligible = [create(run=stopped), create(status="rejected"), create(status="cancelled")]
    for days in (0, -1):
        with pytest.raises(Rejected):
            prune(settings, sessions, pid, days, apply=True)
    with pytest.raises(Rejected):
        prune(settings, sessions, "0" * 32, 1, apply=True)
    report = prune(settings, sessions, pid, 30, apply=True)
    assert report["files"] == 3
    assert all(p.exists() for p in unsafe)
    assert all(not p.exists() for p in eligible)


def test_redirections_and_special_files_never_followed(client, project, settings, tmp_path):
    from agensh_factory.retention import prune

    sessions = client.app.state.sessions
    pid = project["id"]

    def create():
        tid = task(client, project)["id"]
        with sessions.begin() as db:
            row = Attempt(
                project_id=pid,
                task_id=tid,
                runtime="checks",
                ended_at=1,
                status="failed",
                idempotency_key="test",
                workspace=str(tmp_path),
            )
            db.add(row)
            db.flush()
            return settings.data / "attempts" / row.id

    outside = tmp_path / "other-host"
    raw = old_file(outside / "agent.log")
    data = old_file(outside / "events.jsonl")
    first, second, third = create(), create(), create()
    first.parent.mkdir(parents=True, exist_ok=True)
    first.symlink_to(outside, target_is_directory=True)
    second.mkdir()
    (second / "acp").symlink_to(outside, target_is_directory=True)
    third.mkdir()
    (third / "agent.log").symlink_to(raw)
    (third / "agent-acp.log").hardlink_to(raw)
    os.mkfifo(third / "check-0.log")
    report = prune(settings, sessions, pid, 30, apply=True)
    assert report["skipped"] == 3 and not report["files"]
    assert raw.read_text() == data.read_text() == "raw"
    assert (third / "agent.log").is_symlink() and (third / "agent-acp.log").exists()
    assert (third / "check-0.log").is_fifo()


def test_interrupted_apply_does_not_expire_excerpts_or_claim_success(client, project, settings, monkeypatch):
    from agensh_factory import retention

    sessions = client.app.state.sessions
    pid = project["id"]
    tid = task(client, project)["id"]
    with sessions.begin() as db:
        row = Attempt(
            project_id=pid, task_id=tid, runtime="checks", ended_at=1, status="failed", idempotency_key="test"
        )
        db.add(row)
        db.flush()
        key = row.id
        db.add(
            Artifact(
                attempt_id=key, kind="head", position=0, text="old", size=3, digest="a" * 64, captured_at=1
            )
        )
    path = old_file(settings.data / "attempts" / key / "agent.log")

    def deny(*args, **kwargs):
        raise PermissionError("private host details")

    with monkeypatch.context() as mp:
        mp.setattr(retention.os, "unlink", deny)
        with pytest.raises(Rejected, match=key):
            retention.prune(settings, sessions, pid, 10, apply=True, expire_excerpts=True)
    assert path.exists()
    with sessions() as db:
        assert db.scalar(select(Artifact)).text == "old"
        assert db.scalar(select(Event).where(Event.kind == "retention.requested"))
        assert not db.scalar(select(Event).where(Event.kind == "retention.applied"))
    assert retention.prune(settings, sessions, pid, 10, apply=True, expire_excerpts=True)["files"] == 1
    assert not path.exists()
