"""Server-owned ACP assignment manifest and receiver receipt validation."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from .assignment import identity, options, validate
from .execution import Unconfirmed


def command(settings, run, attempt, prompt):
    directory = settings.data / "attempts" / attempt.id / "acp"
    directory.mkdir(parents=True, exist_ok=True)
    version = re.search(r"\b\d+\.\d+\.\d+\b", (run.preflight or {}).get("harness_version", ""))
    if not version:
        raise ValueError("Run has no verified harness version; start/preflight it first")
    binary = shutil.which(settings.codex_binary)
    if not binary:
        raise ValueError("Run harness executable is no longer available")
    installed = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=10, check=True)
    current = re.search(r"\b\d+\.\d+\.\d+\b", installed.stdout)
    if not current or current.group() != version.group():
        raise ValueError("Harness version changed since run preflight; create a new run")
    value = {
        **identity(attempt),
        **options(attempt, run),
        "version": version.group(),
        "agensh_root": str(settings.agensh_root),
        "codex_binary": binary,
        "prompt": prompt,
        "planning": bool((attempt.agent_profile or {}).get("planning")),
        "verifying": (getattr(attempt, "flow", None) or {}).get("kind") == "qa",
    }
    path = directory / "assignment.json"
    raw = json.dumps(value).encode()
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return [sys.executable, "-I", "-m", "agensh_factory.acp_worker", "--digest", digest(raw), str(path)]


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read_file(path, limit=10000):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Expected a regular assignment file")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Oversized assignment file")
    return raw


def manifest(path, expected):
    raw = read_file(path, 512 * 1024)
    if path.name != "assignment.json" or digest(raw) != expected:
        raise ValueError("Assignment changed after dispatch")
    return json.loads(raw)


def verify(config, directory):
    expected = json.loads(read_file(directory.parent / "execution.receipt"))
    validate(expected)
    validate(config)
    if (
        not expected.get("run_id")
        or directory.name != "acp"
        or directory.parent.name != expected["attempt_id"]
        or directory.resolve() != directory
        or Path.cwd() != directory.parent / "work"
        or any(config.get(k) != v for k, v in expected.items())
    ):
        raise ValueError("Receipt does not match the leased assignment and checkout")
    return expected


def read_grant(stream, fields, session):
    raw = stream.readline(4096)
    if not raw or json.loads(raw) != {**fields, "native_session": session}:
        raise ValueError("No current grant for the leased native session")


def receipt(directory, row):
    value = json.loads(read_file(directory / "receipt.json", 256 * 1024))
    validate(value)
    if any(value.get(k) != v for k, v in identity(row).items()):
        raise ValueError("Receipt belongs to a different assignment")
    return value


def grant(directory, row, output):
    """Run under the lease lock, once, over the receiver's private stdin pipe."""
    if row.cancel_requested or not row.native_session:
        return False
    try:
        value = receipt(directory, row)
    except FileNotFoundError:
        return False
    except (OSError, ValueError, TypeError) as error:
        raise Unconfirmed("Invalid receiver identity") from error
    if value.get("state") != "running":
        return False
    if row.native_session != value.get("native_session"):
        raise Unconfirmed("Native session changed before grant")
    data = {**identity(row), "native_session": row.native_session}
    try:
        output.write(json.dumps(data).encode() + b"\n")
        output.flush()
    except OSError as error:
        raise Unconfirmed("Cannot verify receipt of session grant") from error
    return True


def startup_refused(directory, row):
    """Only after a clean shutdown with no grant sent by the supervisor."""
    try:
        value = receipt(directory, row)
    except (OSError, ValueError, TypeError, RecursionError):
        return False
    return (
        value.get("state") == "failed"
        and "native_session" in value
        and value["native_session"] is None
        and row.native_session is None
        and not row.telemetry_error
        and value.get("telemetry_write_failures") == 0
    )


def confirmed(directory, row):
    try:
        value = receipt(directory, row)
    except (OSError, ValueError, TypeError) as error:
        raise Unconfirmed("Missing or invalid ACP receipt. Reconcile before retry") from error
    if value.get("state") == "failed":
        return False
    if (
        value.get("state") != "completed"
        or not row.native_session
        or value.get("native_session") != row.native_session
    ):
        raise Unconfirmed("No final receipt for the observed native session. Reconcile before retry")
    return value if value.get("telemetry_write_failures") == 0 else None
