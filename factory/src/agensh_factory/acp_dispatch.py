"""Server-owned ACP assignment manifest and receiver receipt validation."""

import json
import os
import re
import shutil
import subprocess
import sys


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
        "project_id": attempt.project_id,
        "run_id": run.id,
        "attempt_id": attempt.id,
        "task_id": attempt.task_id,
        "generation": attempt.generation,
        "timeout": run.timeout,
        "model": run.model,
        "version": version.group(),
        "agensh_root": str(settings.agensh_root),
        "codex_binary": binary,
        "prompt": prompt,
    }
    path = directory / "assignment.json"
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    return [sys.executable, "-I", "-m", "agensh_factory.acp_worker", str(path)]


def confirmed(settings, attempt):
    path = settings.data / "attempts" / attempt.id / "acp" / "receipt.json"
    if not path.is_file() or path.stat().st_size > 10000:
        return False
    receipt = json.loads(path.read_text())
    return (
        receipt.get("attempt_id") == attempt.id
        and receipt.get("generation") == attempt.generation
        and receipt.get("run_id") == attempt.run_id
        and receipt.get("task_id") == attempt.task_id
        and receipt.get("state") == "completed"
        and receipt.get("telemetry_write_failures") == 0
    )
