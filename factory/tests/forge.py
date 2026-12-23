"""Disposable loopback-only Gitea for opt-in integration and release tests."""

import contextlib
import os
import socket
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from agensh_factory.execution import private_json

IMAGE = "docker.gitea.com/gitea:1.22.6"


def docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError(f"Local Docker {args[0]} failed with exit code {result.returncode}")
    return result.stdout.strip()


class Forge:
    def __init__(self, container, url):
        self.container, self.url = container, url

    def provision(self, username):
        result = docker(
            "exec",
            "-u",
            "git",
            self.container,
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
        line = next(line for line in result.splitlines() if "generated random password" in line.lower())
        return {"username": username, "password": line.split()[-1].strip("'\\`\"")}

    def client(self, account):
        return httpx.Client(
            base_url=self.url + "/api/v1",
            trust_env=False,
            timeout=15,
            auth=(account["username"], account["password"]),
        )

    def source(self, data: Path, owner, name):
        with self.client(owner) as client:
            response = client.post(
                "/user/repos",
                json={"name": name, "private": True, "auto_init": True, "default_branch": "main"},
            )
            response.raise_for_status()
            url = self.url + "/" + owner["username"] + "/" + name + ".git"
        (data / "secrets").mkdir(mode=0o700, exist_ok=True)
        private_json(data / "secrets" / "source.json", owner)
        private_json(data / "sources.json", {"team": {"url": url, "credential": "source"}})
        return url


@contextlib.contextmanager
def disposable_forge():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    container = docker(
        "run",
        "-d",
        "--rm",
        "--name",
        "factory-test-" + uuid4().hex[:12],
        "--label",
        "io.agensh.factory=disposable",
        "-p",
        f"127.0.0.1:{port}:3000",
        "-e",
        "GITEA__database__DB_TYPE=sqlite3",
        "-e",
        "GITEA__server__ROOT_URL=" + url + "/",
        "-e",
        "GITEA__service__DISABLE_REGISTRATION=true",
        "-e",
        "GITEA__security__INSTALL_LOCK=true",
        "-e",
        "GITEA__server__DISABLE_SSH=true",
        "-e",
        "GITEA__actions__ENABLED=false",
        IMAGE,
    )
    try:
        deadline = time.monotonic() + 60
        with httpx.Client(trust_env=False, timeout=2) as client:
            while True:
                try:
                    response = client.get(url + "/api/v1/version")
                    if response.is_success and response.json()["version"] == "1.22.6":
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() > deadline:
                    raise RuntimeError("Gitea did not become ready")
                time.sleep(0.25)
        yield Forge(container, url)
    finally:
        docker("stop", "--timeout", "3", container)


@pytest.fixture(scope="session")
def forge():
    if os.environ.get("FACTORY_TEST_GITEA") != "1":
        pytest.skip("Set FACTORY_TEST_GITEA=1 to use a disposable Gitea container")
    with disposable_forge() as instance:
        yield instance
