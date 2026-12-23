"""Bounded, read-only runner checks. Diagnostics contain no command output or credentials."""

import re
import shutil
import subprocess
import time

from .domain import Rejected
from .gitops import mirror_path, resolve, safe_check
from .sources import source_head

GITEA_IMAGE = "docker.gitea.com/gitea:1.22.6"
CI_IMAGE = "python:3.13-slim-bookworm"


def output(args, failure):
    try:
        result = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=12, check=True)
        return result.stdout[:1024].decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        raise Rejected(failure) from None


def docker_host():
    missing = "Docker unavailable. Check the runner's daemon, context and permissions"
    info = output(["docker", "info", "--format", "{{.NCPU}} {{.MemTotal}} {{.ServerVersion}}"], missing)
    match = re.fullmatch(r"(\d+) (\d+) (\d+\.\d+\.\d+)[\w.+-]*", info)
    if not match:
        raise Rejected(missing)
    cpus, memory = int(match[1]), int(match[2])
    if cpus < 1 or memory < 1024**3:
        raise Rejected("Increase Docker capacity to at least 1 CPU and 1 GiB RAM")
    failure = "Install the Docker Compose v2 or later CLI plugin on the runner"
    compose = output(["docker", "compose", "version", "--short"], failure)
    version = re.fullmatch(r"v?(\d+)\.\d+\.\d+[\w.+-]*", compose)
    if not version or int(version[1]) < 2:
        raise Rejected(failure)
    result = dict(cpus=cpus, memory_bytes=memory, version=match[3], compose_version=compose)
    for label, image in (("gitea", GITEA_IMAGE), ("ci", CI_IMAGE)):
        failure = f"Missing local Docker image. Run docker pull {image} on the runner"
        identifier = output(["docker", "image", "inspect", image, "--format", "{{.Id}}"], failure)
        if not re.fullmatch("sha256:[a-f0-9]{64}", identifier):
            raise Rejected(failure)
        result[label + "_image_id"] = identifier
    return result


def harness(settings, runtime):
    binary = shutil.which(settings.codex_binary)
    if not binary:
        raise Rejected("Codex executable not found on the runner host")
    failure = "Cannot verify Codex version. Check FACTORY_CODEX_BINARY"
    version = output([binary, "--version"], failure).splitlines()
    if not version or not re.fullmatch(r"codex-cli \d+\.\d+\.\d+", version[0]):
        raise Rejected(failure)
    output([binary, "login", "status"], "Run codex login as the worker account before starting this run")
    paths = ["tasks/software_factory/assignment.py"]
    if runtime == "agensh":
        paths.extend(["skills/infra/acp.py", "core/agent/codex/acp.py", "core/agent/acp_events.py"])
    if not all((settings.agensh_root / path).is_file() for path in paths):
        raise Rejected("Agensh source not found. Configure FACTORY_AGENSH_ROOT")
    return version[0]


def probe(settings, project, run):
    if not run.checks:
        raise Rejected("Configure acceptance commands before starting a run")
    for command in run.checks:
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
    result = dict(
        ok=True,
        runtime=run.runtime,
        transport="agensh-acp-stdio" if run.runtime == "agensh" else "local",
        checks=len(run.checks),
        source_sha=source,
        mirror_sha=mirror,
        disk_free_bytes=disk.free,
        at=time.time(),
    )
    if run.runtime != "checks":
        result["harness_version"] = harness(settings, run.runtime)
    if run.delivery == "gitea":
        result["docker"] = docker_host()
    return result
