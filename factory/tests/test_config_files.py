import os
import subprocess
import sys

import pytest
from sqlalchemy.engine import make_url

from agensh_factory.config import Settings, initialize


def test_database_secret_read_as_single_literal_password(tmp_path, monkeypatch):
    data = tmp_path / "data"
    initialize(data, "operator", "bootstrap-tests-123")
    secret = tmp_path / "mysql.secret"
    password = "quoted % #@+/very:private?"
    secret.write_text(password + "\n")
    monkeypatch.setenv("FACTORY_DATA", str(data))
    monkeypatch.setenv("FACTORY_DATABASE_URL", "mysql+pymysql://factory@db:3306/factory?charset=utf8mb4")
    monkeypatch.setenv("FACTORY_DATABASE_PASSWORD_FILE", str(secret))
    url = make_url(Settings.load().database_url)
    assert url.password == password and url.database == "factory"
    assert url.query["charset"] == "utf8mb4"
    for invalid in ("", "first\nsecond", "x" * 16385):
        secret.write_text(invalid)
        with pytest.raises(RuntimeError, match="FACTORY_DATABASE_PASSWORD_FILE"):
            Settings.load()
    secret.write_text(password)
    for original in ("sqlite:///local", "mysql+pymysql://operator:old@db/db", "broken"):
        monkeypatch.setenv("FACTORY_DATABASE_URL", original)
        with pytest.raises(RuntimeError) as caught:
            Settings.load()
        assert password not in str(caught.value) and original not in str(caught.value)


def test_operator_bootstrap_is_one_time_and_does_not_print_secrets(tmp_path):
    secret = tmp_path / "auth"
    password = "private-bootstrap-test"
    secret.write_text(password + "\n")
    data = tmp_path / "data"

    def init(**more):
        env = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
        result = subprocess.run(
            [sys.executable, "-m", "agensh_factory.cli", "init"],
            capture_output=True,
            text=True,
            input="",
            timeout=12,
            env={**env, "FACTORY_DATA": str(data), "FACTORY_INIT_PASSWORD_FILE": str(secret), **more},
        )
        assert password not in result.stdout + result.stderr
        return result

    assert init(FACTORY_INIT_PASSWORD=password).returncode != 0
    assert not (data / "operator.json").exists()
    assert init().returncode == 0
    account = (data / "operator.json").read_text()
    assert password not in account
    assert init().returncode != 0
    assert (data / "operator.json").read_text() == account


def test_operator_reset_is_offline_and_revokes_only_owner(settings, monkeypatch):
    from fastapi.testclient import TestClient
    from process_host import Host
    from test_auth import member

    from agensh_factory.api import create_app
    from agensh_factory.auth import COOKIE

    host = Host(settings)
    original = (settings.data / "operator.json").read_bytes()
    password = "private-new-operator-pass"

    def reset(new):
        result = subprocess.run(
            [*host.exe, "reset-password", "operator", "--password-stdin"],
            env=host.env,
            input=new + "\n",
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert new not in result.stdout + result.stderr
        return result

    def login(web, secret):
        return web.post("/api/login", json={"username": "operator", "password": secret}).status_code

    headers = {"x-factory-request": "1"}
    with TestClient(create_app(settings), headers=headers) as web:
        assert login(web, "test-password-123") == 200
        user = member(web)
        owner_token = web.cookies[COOKIE]
        member_token = user.cookies[COOKIE]
        assert "in use" in reset(password).stderr
    assert reset("tiny").returncode != 0
    assert (settings.data / "operator.json").read_bytes() == original
    assert reset(password).returncode == 0
    assert password.encode() not in (settings.data / "operator.json").read_bytes()
    for key, value in host.env.items():
        if key.startswith("FACTORY_"):
            monkeypatch.setenv(key, value)
    with TestClient(create_app(Settings.load()), headers=headers) as web:
        web.cookies.set(COOKIE, member_token)
        assert web.get("/api/me").json()["username"] == "alice"
        web.cookies.set(COOKIE, owner_token)
        assert web.get("/api/me").status_code == 401
        assert login(web, "test-password-123") == 401
        assert login(web, password) == 200


def test_task_timeout_is_adaptive_unless_set(tmp_path, monkeypatch):
    data = tmp_path / "data"
    initialize(data, "operator", "bootstrap-tests-123")
    monkeypatch.setenv("FACTORY_DATA", str(data))
    monkeypatch.delenv("FACTORY_TASK_TIMEOUT", raising=False)
    assert Settings.load().adaptive_timeout
    monkeypatch.setenv("FACTORY_TASK_TIMEOUT", "7200")
    settings = Settings.load()
    assert not settings.adaptive_timeout and settings.timeout == 7200
    for invalid in ("0", "86401"):
        monkeypatch.setenv("FACTORY_TASK_TIMEOUT", invalid)
        with pytest.raises(ValueError, match="FACTORY_TASK_TIMEOUT"):
            Settings.load()


def test_compose_only_forwards_explicit_task_timeout(tmp_path):
    """Render the deployment on the client. No engine or privileged containers are needed."""
    import json
    import shutil
    from pathlib import Path

    if (
        not shutil.which("docker")
        or subprocess.run(["docker", "compose", "version"], capture_output=True, timeout=10).returncode
    ):
        pytest.skip("Docker Compose CLI unavailable")
    deploy = Path(__file__).resolve().parents[1] / "deploy"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FACTORY_", "COMPOSE_"))}
    env.update(FACTORY_HOME=str(tmp_path), FACTORY_UID="1000")
    command = [
        "docker",
        "compose",
        "--env-file",
        os.devnull,
        "-f",
        str(deploy / "compose.yml"),
        "config",
        "--format",
        "json",
    ]
    for value in (None, "5400"):
        if value:
            env["FACTORY_TASK_TIMEOUT"] = value
        services = json.loads(subprocess.check_output(command, env=env, text=True, timeout=30))["services"]
        for name in ("api", "worker"):
            assert services[name]["environment"].get("FACTORY_TASK_TIMEOUT") == value
    assert not any(
        line.startswith("export FACTORY_TASK_TIMEOUT=")
        for line in (deploy / "env.example").read_text().splitlines()
    )
