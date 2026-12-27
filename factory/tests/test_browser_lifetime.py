"""The browser fixture must leave its port free if the Playwright process disappears."""

import os
import socket
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from process_host import until


@pytest.mark.parametrize("supervised", [True, False], ids=["playwright", "standalone"])
def test_browser_server_lifetime(tmp_path, supervised):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FACTORY_", "GIT_"))}
    env.update(TMPDIR=str(tmp_path), FACTORY_E2E_PORT=str(port))
    if supervised:
        env["FACTORY_E2E_WATCH_STDIN"] = "1"
    url = f"http://127.0.0.1:{port}/healthz"
    with httpx.Client(trust_env=False, timeout=2) as client:
        parent, child = socket.socketpair()
        with (
            parent,
            child,
            subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name("e2e_server.py"))],
                env=env,
                stdin=child,
                start_new_session=True,
            ) as server,
        ):
            try:
                child.close()
                if not supervised:
                    parent.close()

                def ready():
                    assert server.poll() is None
                    try:
                        return client.get(url).json()["ok"]
                    except httpx.TransportError:
                        return False

                until(ready)
                if supervised:
                    # Playwright closes its end even if killed without sending SIGTERM to the web server.
                    parent.close()
                else:
                    server.terminate()
                assert server.wait(timeout=10) == 0
            finally:
                if server.poll() is None:
                    server.kill()
    assert not list(tmp_path.glob("agensh-browser-*"))
