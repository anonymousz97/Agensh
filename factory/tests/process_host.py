"""Independent, disposable CLI processes for unclean shutdown and operational drills."""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

import httpx

from agensh_factory.execution import private_json


def until(probe, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError(f"Timed out waiting for {probe.__name__} after {timeout}s")


def gone(pid):
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return True
    return False


def wait_gone(pid, timeout=20):
    """macOS can briefly deny a probe while the last group member exits."""

    def confirmed():
        try:
            return gone(pid)
        except PermissionError:
            # An inconclusive probe never proves exit. Keep one-off probes strict.
            return False

    until(confirmed, timeout)


class Host:
    def __init__(self, settings):
        self.data = settings.data
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")},
            "FACTORY_DATA": str(settings.data),
            "FACTORY_DATABASE_URL": settings.database_url,
            "FACTORY_REPOSITORY_ROOT": str(settings.repository_root),
            "FACTORY_AGENSH_ROOT": str(settings.agensh_root),
            "FACTORY_TASK_TIMEOUT": "120",
            "FACTORY_MAX_WORKERS": str(settings.max_workers),
        }
        private_json(
            self.data / "operator.json",
            dict(
                username=settings.username,
                password_hash=settings.password_hash,
                signing_key=settings.signing_key,
            ),
        )
        self.exe = [sys.executable, "-m", "agensh_factory.cli"]

    @contextmanager
    def process(self, *args):
        with (self.data / (args[0] + ".log")).open("ab") as log:
            child = subprocess.Popen(
                [*self.exe, *args],
                stdout=log,
                stderr=log,
                stdin=subprocess.DEVNULL,
                env=self.env,
                start_new_session=True,
            )
            try:
                yield child
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=5)
                        raise

    def worker(self):
        return self.process("worker")

    @contextmanager
    def api(self, *, password="test-password-123"):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        with (
            self.process("serve", "--port", str(port)) as api,
            httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                trust_env=False,
                headers={"x-factory-request": "1"},
                timeout=5,
            ) as client,
        ):

            def ready():
                assert api.poll() is None
                try:
                    return client.get("/readyz").is_success
                except httpx.TransportError:
                    return False

            until(ready)
            result = client.post("/api/login", json={"username": "operator", "password": password})
            result.raise_for_status()
            yield api, client

    def recover(self, attempt):
        return subprocess.run(
            [
                *self.exe,
                "recover",
                attempt,
                "--confirm-stopped",
                "--reason",
                "Verified stopped receiver and private evidence",
            ],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def metadata(self, attempt):
        return json.loads((self.data / "attempts" / attempt / "process.json").read_text())


def kill(child):
    assert child.poll() is None
    child.kill()
    assert child.wait(10) < 0
