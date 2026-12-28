import hashlib
import os
import subprocess

import pytest
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import text

from agensh_factory.api import create_app
from agensh_factory.config import Settings
from agensh_factory.db import connect, migrate
from agensh_factory.gitops import git
from agensh_factory.models import Base


def pytest_addoption(parser):
    parser.addoption(
        "--factory-part",
        type=int,
        choices=(1, 2, 3),
        help="Run one of the three disjoint backend partitions in Factory CI",
    )


def pytest_collection_modifyitems(config, items):
    part = config.getoption("--factory-part")
    if part is None:
        return
    selected, other = [], []
    for item in items:
        # Keep all database and scenario variants together. IDs may include random fixture values.
        test_id = item.nodeid.partition("[")[0]
        bucket = int.from_bytes(hashlib.sha256(test_id.encode()).digest()[:4], "big") % 3 + 1
        (selected if bucket == part else other).append(item)
    if other:
        config.hook.pytest_deselected(items=other)
        items[:] = selected


@pytest.fixture
def repository(tmp_path):
    path = tmp_path / "source"
    path.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@localhost")
    (path / "README.md").write_text("baseline\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "Initial")
    return path


@pytest.fixture(scope="session")
def mysql_test_schema():
    """A second test process must not tear down tables while the first still uses them."""
    url = os.environ["FACTORY_TEST_MYSQL_URL"]
    assert url.rsplit("/", 1)[-1] == "factory_test", "Only the disposable factory_test schema can be reset"
    engine, _ = connect(url)
    try:
        with engine.connect() as guard:
            if guard.scalar(text("SELECT GET_LOCK('agensh_factory_test_reset', 300)")) != 1:
                pytest.fail("Timed out waiting for exclusive use of the disposable MySQL schema")
            try:
                yield url
            finally:
                guard.execute(text("SELECT RELEASE_LOCK('agensh_factory_test_reset')"))
    finally:
        engine.dispose()


@pytest.fixture(params=["sqlite", "mysql"] if os.environ.get("FACTORY_TEST_MYSQL_URL") else ["sqlite"])
def settings(tmp_path, request):
    data = tmp_path / "state"
    data.mkdir()
    url = f"sqlite:///{data / 'test.db'}"
    if request.param == "mysql":
        url = request.getfixturevalue("mysql_test_schema")
        engine, _ = connect(url)
        Base.metadata.drop_all(engine)
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE IF EXISTS alembic_version"))
        engine.dispose()
    value = Settings(
        data=data,
        database_url=url,
        repository_root=tmp_path,
        username="operator",
        password_hash=PasswordHash.recommended().hash("test-password-123"),
        signing_key="fixture-signing-key-for-tests-only",
        timeout=3,
    )
    migrate(value.database_url)
    return value


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings), headers={"x-factory-request": "1"}) as client:
        response = client.post("/api/login", json={"username": "operator", "password": "test-password-123"})
        assert response.status_code == 200
        yield client


@pytest.fixture
def project(client, repository):
    response = client.post(
        "/api/projects",
        json={
            "name": "Fixture",
            "repository": str(repository),
            "checks": [["python3", "-c", "print('checked')"]],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def task(client, project, **extra):
    response = client.post(
        f"/api/projects/{project['id']}/tasks",
        json={"title": "Verify baseline", "criteria": "All configured checks pass", **extra},
    )
    assert response.status_code == 201, response.text
    return response.json()


def dispatch(client, project, item, key="fixture-command-1", runtime="checks"):
    return client.post(
        f"/api/projects/{project['id']}/tasks/{item['id']}/dispatch",
        json={"version": item["version"], "runtime": runtime, "idempotency_key": key},
    )
