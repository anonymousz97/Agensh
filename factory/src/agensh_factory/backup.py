"""Local, trusted offline archives. The caller holds exclusive deployment access."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text

from .acp_dispatch import read_file
from .domain import Rejected
from .evidence import excerpt
from .execution import private_json
from .git_read import SHA
from .gitops import GitError, git, mirror_path, resolve
from .maintenance import writable
from .models import Base, Project, identifier

FORMAT = 1
MAX_RECORD = 16 * 1024 * 1024
IDENTIFIER = re.compile("[0-9a-f]{32}")


def schema():
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    return ScriptDirectory.from_config(config).get_current_head()


def tables():
    return {
        t.name: t for t in Base.metadata.sorted_tables if t.name not in ("login_sessions", "worker_snapshot")
    }


def descriptor(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise Rejected("Expected a regular file in the archive")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        return dict(
            size=os.fstat(stream.fileno()).st_size, sha256=hashlib.file_digest(stream, "sha256").hexdigest()
        )


def portable(table, row):
    values = dict(row)
    if table == "accounts":
        del values["password_hash"]
    if table == "control":
        values.update(paused=True, runner_heartbeat=None)
    if table == "runs":
        values.update(prepare_token=None, prepare_until=None)
    if table in ("deliveries", "conflicts"):
        values.update(lease_id=None, lease_until=None)
    if table == "attempts":
        values.update(workspace=None, telemetry_identity=None, lease_until=None)
    if table == "usage_feeds":
        values["identity"] = None
    # Interrupted workers may not have stripped excerpts from their checks yet.
    for field in ("checks", "base_checks"):
        if table in ("attempts", "deliveries") and values.get(field):
            for check in values[field]:
                if check.get("output"):
                    check["output"] = excerpt(check["output"])
    return values


def dump_table(db, table, path):
    query = select(table).order_by(*table.primary_key.columns).execution_options(yield_per=256)
    count = 0
    with os.fdopen(os.open(path, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600), "wb") as stream:
        for row in db.execute(query).mappings():
            raw = (
                json.dumps(portable(table.name, row), separators=(",", ":"), allow_nan=False).encode() + b"\n"
            )
            if len(raw) > MAX_RECORD:
                raise Rejected("An archive record exceeded 16 MiB")
            stream.write(raw)
            count += 1
        stream.flush()
        os.fsync(stream.fileno())
    return {**descriptor(path), "count": count}


def bundle(settings, project, root):
    if not IDENTIFIER.fullmatch(project.id):
        raise Rejected("Invalid project ID")
    mirror = mirror_path(settings, project)
    if not mirror.is_dir() or mirror.resolve() != mirror:
        raise Rejected("Project mirror missing or redirected: " + project.id)
    dest = root / (project.id + ".bundle")
    try:
        head = resolve(mirror, "refs/heads/" + project.base_branch)
        git(mirror, "bundle", "create", str(dest), "--all", timeout=600)
        dest.chmod(0o600)
        git(mirror, "bundle", "verify", str(dest), timeout=600)
    except (OSError, GitError, subprocess.SubprocessError):
        raise Rejected("Cannot back up project mirror " + project.id) from None
    return {**descriptor(dest), "base": project.base_branch, "head": head}


def backup(settings, sessions, destination):
    root = destination.expanduser().absolute()
    if root.resolve().is_relative_to(settings.data) or root.exists() or root.is_symlink():
        raise Rejected("Choose a new destination outside the Factory data directory")
    root.mkdir(mode=0o700, parents=True)
    try:
        with sessions.begin() as db:
            if db.scalar(text("SELECT version_num FROM alembic_version")) != schema():
                raise Rejected("Migrate before capturing an archive")
            writable(db)
            manifest = {
                "format": FORMAT,
                "schema": schema(),
                "id": identifier(),
                "created_at": time.time(),
                "operator": settings.username,
                "tables": {
                    name: dump_table(db, table, root / (name + ".jsonl")) for name, table in tables().items()
                },
                "projects": {p.id: bundle(settings, p, root) for p in db.scalars(select(Project))},
            }
        private_json(root / "manifest.json", manifest)
        return verify(root)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def verify(root):
    """Check size and digest before any import. Only consume trusted operator-created archives."""
    if root.is_symlink() or not root.is_dir():
        raise Rejected("Choose a local backup directory")
    try:
        data = json.loads(read_file(root / "manifest.json", MAX_RECORD))
        if (
            data["format"] != FORMAT
            or data["schema"] != schema()
            or not IDENTIFIER.fullmatch(data["id"])
            or not isinstance(data["operator"], str)
            or not isinstance(data["projects"], dict)
            or set(data["tables"]) != set(tables())
        ):
            raise Rejected("Invalid archive format, schema or table set")
        expected = {"manifest.json"}
        for name, info in data["tables"].items():
            file = name + ".jsonl"
            expected.add(file)
            if (
                type(info["count"]) is not int
                or info["count"] < 0
                or info != {**descriptor(root / file), "count": info["count"]}
            ):
                raise Rejected("Archive checksum mismatch in " + name)
        for pid, info in data["projects"].items():
            if (
                not IDENTIFIER.fullmatch(pid)
                or not SHA.fullmatch(info["head"])
                or not isinstance(info["base"], str)
            ):
                raise Rejected("Invalid mirror identity")
            file = pid + ".bundle"
            expected.add(file)
            if info != {**descriptor(root / file), "head": info["head"], "base": info["base"]}:
                raise Rejected("Git bundle checksum mismatch")
        if (
            expected != {p.name for p in root.iterdir()}
            or len(data["projects"]) != data["tables"]["projects"]["count"]
        ):
            raise Rejected("Unexpected archive contents")
    except Rejected:
        raise
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError):
        raise Rejected("Malformed or incomplete archive") from None
    return data
