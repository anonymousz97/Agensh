"""Compose only controls the isolated service set bearing the run's ownership labels."""

import contextlib
import json
import os
import re
import subprocess
import time

import httpx

from .acp_runtime import load_core
from .domain import Rejected
from .execution import private_json
from .forge import Forge, api
from .gitops import mirror_path
from .models import identifier


def docker(*args, timeout=30):
    try:
        result = subprocess.run(
            ["docker", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env={k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "FACTORY_"))},
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        raise Rejected("Cannot confirm Docker command. Check runner daemon and permissions") from None
    if result.returncode:
        raise Rejected(
            f"Docker {args[0]} returned {result.returncode}. Check local image, capacity and run labels"
        )
    return result.stdout.strip()


def name(run):
    if not all(re.fullmatch(r"[a-f0-9]{32}", value) for value in (run.id, run.project_id)):
        raise Rejected("Invalid scope for Compose")
    return "agensh-run-" + run.id


def render(settings, run, image):
    name(run)
    if not re.fullmatch("sha256:[a-f0-9]{64}", image):
        raise Rejected("Invalid Gitea image identifier")
    profile = load_core(settings.agensh_root, "delivery_stack", "tasks/software_factory/compose_profile.py")
    return profile.delivery_stack(run.project_id, run.id, image)


def write_spec(directory, doc):
    path = directory / "compose.json"
    if path.is_symlink() or (path.exists() and json.loads(path.read_text()) != doc):
        raise Rejected("Run Compose policy changed. Inspect the stored policy")
    if not path.exists():
        private_json(path, doc)


def resources(run, kind):
    label = "label=com.docker.compose.project=" + name(run)
    flags = ["--all"] if kind == "container" else []
    ids = docker(kind, "ls", *flags, "-q", "--filter", label).splitlines()
    for key in ids:
        labels = "{{json .Config.Labels}}" if kind == "container" else "{{json .Labels}}"
        metadata = json.loads(docker(kind, "inspect", key, "--format", labels))
        if not isinstance(metadata, dict) or (
            metadata.get("io.agensh.run") != run.id
            or metadata.get("io.agensh.project") != run.project_id
            or (kind == "container" and metadata.get("com.docker.compose.service") != "gitea")
        ):
            raise Rejected("Refusing to manage a different run's Docker resource")
    if len(ids) > 1:
        raise Rejected("Unexpected additional Docker resources in this run")
    return ids


def owned(run):
    return {kind: resources(run, kind) for kind in ("container", "network", "volume")}


def container(run):
    keys = resources(run, "container")
    return keys[0] if keys else None


def compose(run, directory, *args):
    return docker(
        "compose",
        "--env-file",
        os.devnull,
        "-p",
        name(run),
        "-f",
        str(directory / "compose.json"),
        *args,
        timeout=100,
    )


def endpoint(key):
    address = docker("port", key, "3000/tcp")
    if not re.fullmatch(r"127\.0\.0\.1:[1-9][0-9]{0,4}", address):
        raise Rejected("Expected exactly one loopback Gitea port")
    return "http://" + address


def wait_ready(origin):
    deadline = time.monotonic() + 70
    with httpx.Client(timeout=2, trust_env=False) as client:
        while time.monotonic() < deadline:
            try:
                response = client.get(origin + "/api/healthz")
                if response.is_success and response.json().get("status") == "pass":
                    return
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(0.4)
    raise Rejected("Gitea 1.22.6 did not become ready. Check the run service")


def create_account(directory, key, account):
    path = directory / (account + ".json")
    if path.exists():
        return read_account(directory, account)
    # An interruption before storing the password leaves an unused account.
    # No Git operation can have used it. Allocate a different username on retry.
    username = "fac-" + identifier()[:20]
    raw = docker(
        "exec",
        "-u",
        "git",
        key,
        "gitea",
        "admin",
        "user",
        "create",
        "--username",
        username,
        "--email",
        username + "@example.org",
        "--random-password",
        "--random-password-length",
        "36",
        "--must-change-password=false",
    )
    for line in raw.splitlines():
        if "generated random password" in line.lower():
            record = {"username": username, "password": line.split()[-1].strip("'\x60\"")}
            private_json(path, record)
            return record
    raise Rejected("Run account could not be provisioned")


def read_account(directory, account):
    path = directory / (account + ".json")
    if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise Rejected("Missing or unsafe run credential permissions")
    return json.loads(path.read_text())


def flush_queues(key):
    # The Git ref is readable before Gitea has finished applying the push
    # to PRs. Wait on the owned forge only. A timeout must stop publication.
    result = docker(
        "exec", "-u", "git", key, "gitea", "manager", "flush-queues", "--timeout", "15s", timeout=25
    )
    if result != "Flushed":
        raise Rejected("Gitea push processing is not confirmed. Check run queues")


@contextlib.contextmanager
def connect(settings, run):
    key = container(run)
    if not key:
        raise Rejected("Gitea container is unavailable")
    origin = endpoint(key)
    owner = read_account(settings.data / "runs" / run.id, "owner")
    with api(origin, owner) as client:
        yield Forge(origin, owner, client, after_push=lambda: flush_queues(key))


def provision(settings, run, project, directory, report, progress):
    spec = render(settings, run, report["docker"]["gitea_image_id"])
    write_spec(directory, spec)
    progress("provision")
    owned(run)
    compose(run, directory, "up", "--detach", "--pull", "never")
    key = container(run)
    if (
        not key
        or docker("container", "inspect", key, "--format", "{{.Image}}") != spec["services"]["gitea"]["image"]
    ):
        raise Rejected("Gitea image identity mismatch")
    wait_ready(endpoint(key))
    progress("seed")
    create_account(directory, key, "owner")
    with connect(settings, run) as repo:
        version = repo.get("/version", root=True).get("version")
        if version != "1.22.6":
            raise Rejected("Unexpected Gitea release. Verify the pinned run image")
        repository_id = repo.seed(mirror_path(settings, project), project.base_branch, report["mirror_sha"])
        from .forge_policy import protect

        protect(repo, project.base_branch)
    report["gitea"] = dict(version=version, repository_id=repository_id, compose_project=name(run))


def shutdown(settings, run, *, purge=False):
    directory = settings.data / "runs" / run.id
    listing = owned(run)
    if not any(listing.values()):
        return
    if directory.resolve() != directory:
        raise Rejected("Run directory ownership mismatch")
    config = json.loads((directory / "policy.json").read_text())
    write_spec(directory, render(settings, run, config["gitea_image_id"]))
    compose(run, directory, "down", "--timeout", "8", *(["--volumes"] if purge else []))
    remaining = owned(run)
    if remaining["container"] or remaining["network"] or (purge and remaining["volume"]):
        raise Rejected("Cannot confirm run shutdown. Reconcile owned Docker resources")
