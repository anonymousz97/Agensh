"""Import into a fresh, offline host. No code from a project checkout is executed."""

import hashlib
import json
import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

from sqlalchemy import delete, select, text
from sqlalchemy.exc import SQLAlchemyError

from .auth import password_hash
from .backup import MAX_RECORD, schema, tables, verify
from .db import write
from .domain import Rejected, audit
from .gitops import GitError, git, resolve
from .models import Base, Control, Project
from .restore_state import hold
from .sources import prepare_repository


def empty(db):
    if db.scalar(text("SELECT version_num FROM alembic_version")) != schema():
        raise Rejected("Initialize the destination database and run migrations first")
    for table in Base.metadata.sorted_tables:
        if table.name != "control" and db.scalar(select(1).select_from(table).limit(1)):
            raise Rejected("Restore requires a fresh database")
    controls = list(db.scalars(select(Control)))
    if (
        len(controls) != 1
        or controls[0].id != 1
        or controls[0].restore_id
        or controls[0].runner_heartbeat
        or controls[0].token_limit
        or controls[0].paused
    ):
        raise Rejected("Destination database is already in use")


def install_git(root, manifest, staging):
    for pid, info in manifest["projects"].items():
        mirror = staging / pid / "repository.git"
        mirror.parent.mkdir(mode=0o700)
        branch = "refs/heads/" + info["base"]
        try:
            git(staging, "check-ref-format", branch)
            git(staging, "clone", "--mirror", "--", str(root / (pid + ".bundle")), str(mirror), timeout=600)
            git(mirror, "config", "--remove-section", "remote.origin")
            git(mirror, "config", "user.name", "Factory Operator")
            git(mirror, "config", "user.email", "factory@localhost")
            git(mirror, "symbolic-ref", "HEAD", branch)
            git(mirror, "fsck", "--full", "--no-dangling", timeout=600)
            if resolve(mirror, branch) != info["head"]:
                raise Rejected("Base revision does not match archived Git bundle")
        except (GitError, OSError, subprocess.SubprocessError):
            raise Rejected("Cannot verify Git bundle for project " + pid) from None


def materialize(table, line, locked_password):
    value = json.loads(line)
    name = table.name
    if not isinstance(value, dict):
        raise Rejected("Invalid archive record")
    if name == "accounts":
        value["password_hash"] = locked_password
    if set(value) != set(table.columns.keys()):
        raise Rejected("Table shape mismatch in " + name)
    if name == "attempts":
        value.update(workspace=None, telemetry_identity=None, lease_until=None)
        if value["checkout"]:
            value["checkout"] = {**value["checkout"], "state": "retired", "seen_at": time.time()}
    elif name == "usage_feeds":
        value.update(identity=None, state="unavailable")
    elif name == "artifacts" and value["text"] is not None:
        raw = value["text"].encode()
        if len(raw) != value["size"] or hashlib.sha256(raw).hexdigest() != value["digest"]:
            raise Rejected("Archived artifact digest mismatch")
    return value


def import_table(db, root, table, entry, locked_password):
    path = root / (table.name + ".jsonl")
    digest = hashlib.sha256()
    count = 0
    batch = []
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        while line := stream.readline(MAX_RECORD + 1):
            if len(line) > MAX_RECORD or not line.endswith(b"\n"):
                raise Rejected("Oversized or partial archive record")
            digest.update(line)
            batch.append(materialize(table, line, locked_password))
            count += 1
            if len(batch) == 100:
                db.execute(table.insert(), batch)
                batch = []
        if batch:
            db.execute(table.insert(), batch)
    if count != entry["count"] or digest.hexdigest() != entry["sha256"]:
        raise Rejected("Record count or digest changed in " + table.name)


def remap(db, settings, overrides):
    changed = set()
    for value in overrides:
        pid, _, path = value.partition("=")
        project = db.get(Project, pid)
        if not project or project.id != pid or pid in changed or not path:
            raise Rejected("Expected a unique project ID and registered source or local repository")
        try:
            project.repository = prepare_repository(settings, path, project.base_branch)
        except GitError:
            raise Rejected("Invalid source mapping for " + pid) from None
        audit(db, pid, "restore.remapped", settings.username)
        changed.add(pid)


def restore(settings, sessions, root, overrides=()):
    root = root.absolute()
    manifest = verify(root)
    if manifest["operator"] != settings.username:
        raise Rejected("Initialize with the original operator username and a new password")
    if any(
        (settings.data / k).exists() or (settings.data / k).is_symlink()
        for k in ("projects", "attempts", "runs")
    ):
        raise Rejected("Restore requires a fresh data directory")
    locked_password = password_hash(secrets.token_urlsafe(48))
    with tempfile.TemporaryDirectory(dir=settings.data, prefix=".restore-") as directory:
        staging = Path(directory) / "projects"
        staging.mkdir(mode=0o700)
        install_git(root, manifest, staging)
        try:
            with write(sessions) as db:
                empty(db)
                db.execute(delete(Control))
                for name, table in tables().items():
                    import_table(db, root, table, manifest["tables"][name], locked_password)
                count = hold(db, settings, manifest)
                remap(db, settings, overrides)
                db.flush()
                # A commit with a lost ACK can leave staged mirrors installed.
                # Never remove them on ambiguous commit, or replace an existing directory.
                projects = settings.data / "projects"
                if projects.exists() or projects.is_symlink():
                    raise Rejected("Destination is no longer empty")
                staging.rename(projects)
        except Rejected:
            raise
        except (SQLAlchemyError, ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError):
            raise Rejected("Cannot confirm archive import. Inspect the destination before retrying") from None
    return manifest["id"], count
