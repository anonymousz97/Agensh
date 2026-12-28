"""Bounded, read-only runner checks. Diagnostics contain no command output or credentials."""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .domain import Rejected
from .gitops import mirror_path, resolve, safe_check, worker_environment
from .sources import source_head

GITEA_IMAGE = "docker.gitea.com/gitea:1.22.6"
CI_IMAGE = "python:3.13-slim-bookworm"


class ProviderUnavailable(Rejected):
    """Only a read-only provider probe may be retried during run startup."""


class SandboxBlocked(Rejected):
    """A local isolation failure requires operator action."""


def output(args, failure, *, cwd=None):
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=12,
            check=True,
            cwd=cwd,
            env=worker_environment(),
        )
        return result.stdout[:1024].decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError) as error:
        if callable(failure):
            raise failure(error) from None
        raise Rejected(failure) from None


def engines():
    endpoint = os.environ.get("FACTORY_CI_DOCKER_HOST")
    if endpoint is not None and not re.fullmatch(r"unix:///[A-Za-z0-9_/.-]+", endpoint):
        raise Rejected("Set FACTORY_CI_DOCKER_HOST to a dedicated local Unix socket")
    flags = ["--host", endpoint] if endpoint else []

    def identity(args):
        value = output(
            ["docker", *args, "info", "--format", "{{.ID}}"], "Cannot confirm Docker daemon identity"
        )
        if not re.fullmatch(r"[a-zA-Z0-9:-]{20,128}", value):
            raise Rejected("Missing Docker daemon identity")
        return hashlib.sha256(value.encode()).hexdigest()

    control = identity([])
    ci = identity(flags) if flags else control
    if flags and control == ci:
        raise Rejected("CI Docker daemon must be separate from the Gitea daemon")
    return flags, dict(control_engine=control, ci_engine=ci, ci_separate=bool(flags))


def ci_flags(run):
    flags, current = engines()
    saved = (run.preflight or {}).get("docker", {})
    if any(saved.get(key) != value for key, value in current.items()):
        raise Rejected("Docker engine changed since preflight. Inspect both daemons before recovery")
    return flags


def docker_host(*, ci_only=False):
    missing = "Docker unavailable. Check the runner's daemon, context and permissions"
    info = output(["docker", "info", "--format", "{{.NCPU}} {{.MemTotal}} {{.ServerVersion}}"], missing)
    match = re.fullmatch(r"(\d+) (\d+) (\d+\.\d+\.\d+)[\w.+-]*", info)
    if not match:
        raise Rejected(missing)
    cpus, memory = int(match[1]), int(match[2])
    if cpus < 1 or memory < 1024**3:
        raise Rejected("Increase Docker capacity to at least 1 CPU and 1 GiB RAM")
    flags, identity = engines()
    result = dict(cpus=cpus, memory_bytes=memory, version=match[3], **identity)
    images = [("ci", CI_IMAGE)]
    if not ci_only:
        failure = "Install the Docker Compose v2 or later CLI plugin on the runner"
        compose = output(["docker", "compose", "version", "--short"], failure)
        version = re.fullmatch(r"v?(\d+)\.\d+\.\d+[\w.+-]*", compose)
        if not version or int(version[1]) < 2:
            raise Rejected(failure)
        result["compose_version"] = compose
        images.insert(0, ("gitea", GITEA_IMAGE))
    for label, image in images:
        failure = f"Missing local Docker image. Load {image} on the {label} daemon"
        args = flags if label == "ci" else []
        identifier = output(["docker", *args, "image", "inspect", image, "--format", "{{.Id}}"], failure)
        if not re.fullmatch("sha256:[a-f0-9]{64}", identifier):
            raise Rejected(failure)
        result[label + "_image_id"] = identifier
    return result


def sandbox_failure(error):
    # Only recognize exact diagnostics from our own probe. Never expose stderr
    # or infer which host security policy is responsible for a denied mount.
    if isinstance(error, subprocess.CalledProcessError):
        denied = {
            b"bwrap: Failed to make / slave: Permission denied",
            b"bwrap: Failed to make / slave: Operation not permitted",
        }
        if any(line in denied for line in (error.stderr or b"").splitlines()):
            return SandboxBlocked("Codex sandbox mount denied. Check AppArmor, seccomp and user namespaces")
    return Rejected("Cannot verify Codex workspace sandbox. Check Linux user namespaces and worker seccomp")


def linux_sandbox(settings, binary):
    # A CLI can report a valid login even if bwrap cannot start. Probe only a
    # disposable directory and never run a repository-supplied command here.
    if sys.platform != "linux":
        return
    program = """from pathlib import Path
Path('inside').touch()
try:
    Path('../outside').touch()
except OSError:
    pass
"""
    try:
        with tempfile.TemporaryDirectory(prefix=".sandbox-", dir=settings.data) as root:
            work = Path(root) / "work"
            work.mkdir()
            output(
                [
                    binary,
                    "sandbox",
                    "-c",
                    'sandbox_mode="workspace-write"',
                    "-c",
                    "sandbox_workspace_write.exclude_slash_tmp=true",
                    "-c",
                    "sandbox_workspace_write.exclude_tmpdir_env_var=true",
                    "--",
                    sys.executable,
                    "-I",
                    "-c",
                    program,
                ],
                sandbox_failure,
                cwd=work,
            )
            if not (work / "inside").is_file() or (Path(root) / "outside").exists():
                raise SandboxBlocked("Codex sandbox failed the workspace write boundary check")
    except OSError as error:
        raise sandbox_failure(error) from None


def harness(settings, runtime):
    binary = shutil.which(settings.codex_binary)
    if not binary:
        raise Rejected("Codex executable not found on the runner host")
    failure = "Cannot verify Codex version. Check FACTORY_CODEX_BINARY"
    version = output([binary, "--version"], failure).splitlines()
    if not version or not re.fullmatch(r"codex-cli \d+\.\d+\.\d+", version[0]):
        raise Rejected(failure)
    output([binary, "login", "status"], "Run codex login as the worker account before starting this run")
    linux_sandbox(settings, binary)
    paths = ["tasks/software_factory/assignment.py"]
    if runtime in ("agensh", "auto"):
        paths.extend(["skills/infra/acp.py", "core/agent/codex/acp.py", "core/agent/acp_events.py"])
    if not all((settings.agensh_root / path).is_file() for path in paths):
        raise Rejected("Agensh source not found. Configure FACTORY_AGENSH_ROOT")
    return version[0]


def probe(settings, project, run):
    if not run.checks:
        raise Rejected("Configure acceptance commands before starting a run")
    for command in [*(getattr(run, "setup", None) or []), *run.checks]:
        try:
            safe_check(command)
        except ValueError:
            raise Rejected("Invalid acceptance command. Use an argument list") from None
        binary = command[0]
        if run.delivery == "local" and "/" not in binary and not shutil.which(binary):
            raise Rejected("An acceptance executable is missing from the worker PATH")
    try:
        disk = shutil.disk_usage(settings.data)
    except OSError:
        raise Rejected("Unable to read runner disk capacity") from None
    if disk.free < 256 * 1024**2:
        raise Rejected("Insufficient disk space on the runner. Free at least 256 MiB")
    if run.workers > settings.max_workers:
        raise Rejected("Run exceeds current worker capacity")
    try:
        source = source_head(settings, project)
        mirror = resolve(mirror_path(settings, project), "refs/heads/" + project.base_branch)
    except (ValueError, OSError, subprocess.SubprocessError):
        raise Rejected("Check the registered repository, branch, mirror and credential permissions") from None
    from .check_quality import analyze

    result = dict(
        ok=True,
        check_warnings=analyze(run.checks)["warnings"],
        runtime=run.runtime,
        transport={"agensh": "agensh-acp-stdio", "auto": "per-role"}.get(run.runtime, "local"),
        checks=len(run.checks),
        source_sha=source,
        mirror_sha=mirror,
        disk_free_bytes=disk.free,
        at=time.time(),
    )
    try:
        if run.runtime == "antigravity":
            from .antigravity import preflight

            _, _, result["harness_version"] = preflight(settings, run)
            result["transport"] = "agy-stream-json"
        elif run.runtime != "checks":
            result["harness_version"] = harness(settings, run.runtime)
    except SandboxBlocked:
        raise
    except Rejected as error:
        raise ProviderUnavailable(str(error)) from None
    if run.delivery == "gitea":
        result["docker"] = docker_host()
    elif run.delivery == "github":
        from . import github_forge

        result["docker"] = docker_host(ci_only=True)
        result["github"] = github_forge.preflight(project, run, mirror)
    return result
