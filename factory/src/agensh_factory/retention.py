"""Offline retention for known logs and optional excerpts. Never traverse a checkout."""

import os
import re
import stat
import time
from contextlib import ExitStack

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import aliased

from .db import write
from .domain import Rejected, audit, get_project
from .maintenance import writable
from .models import Artifact, Attempt, Delivery, Run, SessionTrace, Task, identifier
from .repairs import FINISHED_VERSION_DELTA

LOG = re.compile(r"agent(?:-acp)?\.log|activity\.json|(?:base-)?check-[0-9]+\.log")
ACP = {"activity", "assignment.json", "events.jsonl", "transcript.jsonl", "adapter.log"}
FINAL = ("accepted", "failed", "cancelled", "rejected", "question", "planned")


def eligible(project, cutoff):
    other = aliased(Attempt)
    busy = select(other.id).where(other.task_id == Attempt.task_id, other.status.not_in(FINAL)).exists()
    return (
        select(Attempt.id)
        .outerjoin(Run, Run.id == Attempt.run_id)
        .outerjoin(Delivery, Delivery.attempt_id == Attempt.id)
        .outerjoin(SessionTrace, SessionTrace.attempt_id == Attempt.id)
        .where(
            Attempt.project_id == project,
            Attempt.status.in_(FINAL),
            Attempt.ended_at < cutoff,
            Attempt.slot.is_(None),
            Attempt.lease_until.is_(None),
            Attempt.telemetry_error.is_(None),
            ~busy,
            ~and_(
                Attempt.status == "question",
                Attempt.repair.is_not(None),
                Attempt.head_sha.is_not(None),
                select(Task.id)
                .where(
                    Task.id == Attempt.task_id,
                    Task.status == "question",
                    Task.version == Attempt.request_version + FINISHED_VERSION_DELTA,
                )
                .exists(),
            ),
            or_(Attempt.runtime != "agensh", SessionTrace.closed_at.is_not(None)),
            or_(
                Attempt.run_id.is_(None),
                and_(Run.project_id == project, Run.state == "stopped", Run.desired_state == "stopped"),
            ),
            or_(
                Delivery.attempt_id.is_(None),
                and_(
                    Delivery.project_id == project,
                    Delivery.run_id == Attempt.run_id,
                    Delivery.state.in_(("blocked", "rejected", "merged")),
                    Delivery.locked_project.is_(None),
                    Delivery.lease_id.is_(None),
                ),
            ),
        )
        .order_by(Attempt.id)
    )


def files(stack, data, key, cutoff):
    # Resolve each component independently. Even an acp directory replaced
    # by a link after open cannot redirect the unlink operation.
    def directory(parent, name):
        try:
            fd = os.open(name, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        except FileNotFoundError:
            return None
        stack.callback(os.close, fd)
        return fd

    fd = directory(None, data)
    for name in ("attempts", key):
        if fd is None:
            return []
        fd = directory(fd, name)
    if fd is None:
        return []
    entries = []
    for source in (fd, directory(fd, "acp")):
        if source is None:
            continue
        for name in os.listdir(source):
            if not (LOG.fullmatch(name) if source == fd else name in ACP):
                continue
            meta = os.stat(name, dir_fd=source, follow_symlinks=False)
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise OSError("Unsafe log type")
            if meta.st_mtime < cutoff:
                entries.append((source, name, meta))
    return entries


def remove(settings, sessions, project, key, logs, ids, counts, cutoff, now):
    detail = dict(**counts, cutoff=cutoff, operation=identifier())
    with write(sessions) as db:
        writable(db)
        audit(db, project, "retention.requested", settings.username, detail, key)
    try:
        for fd, name, previous in logs:
            current = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if current != previous or current.st_ctime_ns != previous.st_ctime_ns:
                raise OSError("Changed log")
            os.unlink(name, dir_fd=fd)
    except OSError:
        raise Rejected("Cannot confirm log deletion. Inspect attempt " + key + " before retry") from None
    with write(sessions) as db:
        if ids:
            db.execute(update(Artifact).where(Artifact.id.in_(ids)).values(text=None, expired_at=now))
        audit(db, project, "retention.applied", settings.username, detail, key)


def old_excerpts(db, batch, cutoff):
    by_attempt = {}
    for key, item in db.execute(
        select(Artifact.attempt_id, Artifact.id).where(
            Artifact.attempt_id.in_(batch),
            Artifact.text.is_not(None),
            Artifact.expired_at.is_(None),
            Artifact.captured_at < cutoff,
        )
    ):
        by_attempt.setdefault(key, []).append(item)
    return by_attempt


def prune(settings, sessions, project, days, *, apply=False, expire_excerpts=False, emit=None):
    if not 1 <= days <= 36500:
        raise Rejected("Specify a retention period of 1 to 36500 days")
    with sessions() as db:
        writable(db)
        if get_project(db, project).id != project:
            raise Rejected("Project ID mismatch")
    now = time.time()
    cutoff = now - days * 86400
    total = dict(mode="apply" if apply else "preview", files=0, bytes=0, excerpts=0, skipped=0)
    cursor = ""
    while True:
        with sessions() as db:
            batch = list(db.scalars(eligible(project, cutoff).where(Attempt.id > cursor).limit(100)))
            expired = old_excerpts(db, batch, cutoff) if batch and expire_excerpts else {}
        if not batch:
            return total
        for key in batch:
            cursor = key
            with ExitStack() as stack:
                try:
                    if not re.fullmatch("[a-f0-9]{32}", key):
                        raise OSError("Unsafe attempt ID")
                    logs = files(stack, settings.data, key, cutoff)
                except OSError:
                    total["skipped"] += 1
                    if emit:
                        emit({"attempt_id": key, "skipped": True})
                    continue
                ids = expired.get(key, [])
                if not logs and not ids:
                    continue
                counts = dict(
                    files=len(logs), bytes=sum(item.st_size for _, _, item in logs), excerpts=len(ids)
                )
                if apply:
                    remove(settings, sessions, project, key, logs, ids, counts, cutoff, now)
                if emit:
                    emit(dict(attempt_id=key, **counts))
                for field in counts:
                    total[field] += counts[field]
