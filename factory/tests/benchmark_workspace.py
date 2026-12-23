"""Four concurrent local operators. Target p95 <250 ms per 50-item page at 20k rows.

SQLite is temporary. Setting FACTORY_TEST_MYSQL_URL explicitly resets only the
disposable factory_test schema, just like the integration test fixtures.
"""

import json
import os
import platform
import statistics
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import insert, text
from sqlalchemy.engine import make_url

from agensh_factory.api import create_app
from agensh_factory.config import Settings
from agensh_factory.db import connect, migrate
from agensh_factory.models import Account, Attempt, Base, Event, Membership, Project, Run, Task, Usage

ROWS = 20000
OPERATORS = 4
SAMPLES = 25
TARGET = 250
PASSWORD = "benchmark-only-123"


def seed(settings):
    engine, sessions = connect(settings.database_url)
    if engine.dialect.name == "mysql":
        if make_url(settings.database_url).database != "factory_test":
            raise ValueError("Use the disposable factory_test database")
        Base.metadata.drop_all(engine)
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    migrate(settings.database_url)
    with sessions.begin() as db:
        project = Project(name="Load fixture", repository=str(settings.data))
        db.add(project)
        db.flush()
        for n in range(OPERATORS):
            account = Account(username=f"operator{n}", password_hash=settings.password_hash)
            db.add(account)
            db.flush()
            db.add(Membership(project_id=project.id, username=account.username, role="owner"))
        for base in range(0, ROWS, 500):
            common = [
                dict(id=f"{i:032x}", project_id=project.id, created_at=1750000000 + i // 8)
                for i in range(base, base + 500)
            ]
            db.execute(
                insert(Task),
                [
                    {
                        **row,
                        "title": "Implement a change",
                        "criteria": "Run the complete acceptance suite",
                        "status": "done",
                    }
                    for row in common
                ],
            )
            db.execute(
                insert(Run),
                [
                    {
                        **row,
                        "name": "Delivery",
                        "runtime": "agensh",
                        "checks": [["python3", "-V"]],
                        "state": "stopped",
                    }
                    for row in common
                ],
            )
            db.execute(
                insert(Attempt),
                [
                    {
                        **row,
                        "task_id": row["id"],
                        "run_id": row["id"],
                        "runtime": "agensh",
                        "status": "accepted",
                        "generation": row["id"],
                        "idempotency_key": row["id"],
                    }
                    for row in common
                ],
            )
            db.execute(
                insert(Event),
                [
                    {
                        **row,
                        "actor": "runner",
                        "attempt_id": row["id"],
                        "kind": "session.end",
                        "detail": {"status": "review", "run_id": row["id"]},
                    }
                    for row in common
                ],
            )
            db.execute(
                insert(Usage),
                [
                    {
                        **row,
                        "source_key": row["id"],
                        "attempt_id": row["id"],
                        "run_id": row["id"],
                        "agent": "benchmark",
                        "model": "test",
                        "input_tokens": 500,
                        "output_tokens": 100,
                    }
                    for row in common
                ],
            )
    engine.dispose()
    return project.id


def benchmark(settings, project_id):
    app = create_app(settings)
    barrier = threading.Barrier(OPERATORS, timeout=30)
    paths = ("tasks", "runs", "attempts", "events")

    def measure(client):
        cursors = {}
        results = {kind: [] for kind in paths}
        for sample in range(-3, SAMPLES):
            barrier.wait()
            for kind in paths:
                params = {"limit": 50}
                if kind == "tasks":
                    params["with_delivery"] = True
                if cursors.get(kind):
                    params["cursor"] = cursors[kind]
                start = time.perf_counter()
                response = client.get(f"/api/projects/{project_id}/{kind}/page", params=params)
                response.raise_for_status()
                page = response.json()
                ms = (time.perf_counter() - start) * 1000
                assert len(page["items"]) == 50 and page["next_cursor"]
                if sample >= 0:
                    results[kind].append(ms)
                cursors[kind] = page["next_cursor"]
        return results

    with ExitStack() as stack:
        clients = []
        for n in range(OPERATORS):
            client = stack.enter_context(TestClient(app, headers={"x-factory-request": "1"}))
            client.post(
                "/api/login", json={"username": f"operator{n}", "password": PASSWORD}
            ).raise_for_status()
            clients.append(client)
        with ThreadPoolExecutor(OPERATORS) as pool:
            observations = list(pool.map(measure, clients))
    summary = {}
    for kind in paths:
        times = sorted(t for worker in observations for t in worker[kind])
        summary[kind] = {
            "samples": len(times),
            "p50_ms": round(statistics.median(times), 2),
            "p95_ms": round(times[94], 2),
        }
    result = {
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "database": make_url(settings.database_url).get_backend_name(),
        "transport": "FastAPI TestClient",
        "operators": OPERATORS,
        "rows_per_table": ROWS,
        "page_size": 50,
        "target_ms": TARGET,
        "results": summary,
    }
    print(json.dumps(result, indent=2))
    assert all(row["p95_ms"] < TARGET for row in summary.values())


def main():
    with tempfile.TemporaryDirectory(prefix="factory-workspace-bench-") as directory:
        data = Path(directory)
        url = os.environ.get("FACTORY_TEST_MYSQL_URL") or f"sqlite:///{data / 'test.db'}"
        if make_url(url).get_backend_name() not in ("sqlite", "mysql") or (
            "FACTORY_TEST_MYSQL_URL" in os.environ and make_url(url).get_backend_name() != "mysql"
        ):
            raise ValueError("Expected a disposable MySQL URL")
        settings = Settings(
            data=data,
            database_url=url,
            repository_root=data,
            username="bootstrap",
            password_hash=PasswordHash.recommended().hash(PASSWORD),
            signing_key="benchmark-only-signing-key",
        )
        benchmark(settings, seed(settings))


if __name__ == "__main__":
    main()
