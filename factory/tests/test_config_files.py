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
