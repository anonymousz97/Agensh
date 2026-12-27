"""Four concurrent operators. Target p95 <250 ms per page, <1 s per token or goal report.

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
from agensh_factory.gitops import create_mirror, git
from agensh_factory.models import (
    Account,
    Attempt,
    Base,
    Conflict,
    Event,
    Membership,
    Project,
    Run,
    Task,
    Usage,
)
from agensh_factory.pricing import publish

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
        repo = settings.data / "source"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Load test")
        git(repo, "config", "user.email", "metrics@localhost")
        git(repo, "commit", "--allow-empty", "-qm", "Initial")
        sha = git(repo, "rev-parse", "HEAD")
        project = Project(name="Load fixture", repository=str(repo))
        db.add(project)
        db.flush()
        create_mirror(settings, project)
        price = publish(
            db,
            provider="test",
            model="test",
            version="bench",
            currency="USD",
            effective_at=0,
            input_rate="2",
            output_rate="6",
            write_rate="3",
            read_rate="0.5",
        )
        first = time.time() - 3600
        for n in range(OPERATORS):
            account = Account(username=f"operator{n}", password_hash=settings.password_hash)
            db.add(account)
            db.flush()
            db.add(Membership(project_id=project.id, username=account.username, role="owner"))
        for base in range(0, ROWS, 500):
            common = [
                dict(id=f"{i:032x}", project_id=project.id, created_at=first + i // 8)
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
                        "accepted_attempt_id": row["id"],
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
                        "head_sha": sha,
                        "review": {"head_sha": sha, "actor": "reviewer"},
                        "generation": row["id"],
                        "native_session": row["id"],
                        "received_at": row["created_at"],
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
                        "kind": "assignment.collision" if int(row["id"], 16) % 10 == 0 else "session.end",
                        "detail": {"status": "review", "run_id": row["id"]},
                    }
                    for row in common
                ],
            )
            db.execute(
                insert(Conflict),
                [
                    {
                        **row,
                        "owner": "operator0",
                        "base_ref": "main",
                        "head_ref": "main",
                        "base_sha": sha,
                        "head_sha": sha,
                        "status": "clean",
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
                        "provider": "test",
                        "price_id": price.id,
                        "input_tokens": 500,
                        "output_tokens": 100,
                        "cached_tokens": 0,
                        "cache_creation_tokens": 0,
                        "raw_usage": {"cached_input_tokens": 0, "cache_creation_input_tokens": 0},
                    }
                    for row in common
                ],
            )
        query = "SELECT id FROM events WHERE project_id=:id AND kind='assignment.collision' ORDER BY created_at DESC,id DESC LIMIT 51"
        mysql = engine.dialect.name == "mysql"
        rows = (
            db.execute(text(("EXPLAIN " if mysql else "EXPLAIN QUERY PLAN ") + query), {"id": project.id})
            .mappings()
            .all()
        )
        keys = [row["key" if mysql else "detail"] for row in rows]
        assert any("ix_events_project_kind_created" in str(key) for key in keys), keys
        # The worker scans active containers across all projects. SQLite may prefer
        # the project/time index for the separate, ordered operator view.
        query = (
            "SELECT id FROM runs WHERE delivery='gitea' AND state IN ('running','blocked','pausing','paused')"
        )
        if mysql:
            query += " AND project_id=:id ORDER BY created_at DESC LIMIT 100"
        rows = db.execute(text(("EXPLAIN " if mysql else "EXPLAIN QUERY PLAN ") + query), {"id": project.id})
        keys = [row["key" if mysql else "detail"] for row in rows.mappings()]
        assert any("ix_runs_delivery_state_project" in str(key) for key in keys), keys
    engine.dispose()
    return project.id


def benchmark(settings, project_id):
    app = create_app(settings)
    barrier = threading.Barrier(OPERATORS, timeout=30)
    pages = ("tasks", "runs", "attempts", "events", "progress", "conflicts")
    paths = {name: name + "/page" for name in pages}
    paths.update(counts="progress", claims="conflicts/claims", capacity="capacity", usage="usage")
    paths.update(autonomy="autonomy", forecast="goal-estimate")

    def measure(client):
        cursors = {}
        results = {kind: [] for kind in paths}
        for sample in range(-3, SAMPLES):
            barrier.wait()
            for kind in paths:
                params = {} if kind in ("counts", "capacity", "usage") else {"limit": 50}
                if kind == "tasks":
                    params["with_delivery"] = True
                if kind == "usage":
                    params["include_efficiency"] = "true"
                if kind == "autonomy":
                    params = {"limit": 200}
                if kind == "forecast":
                    params = {"run_id": f"{ROWS - 1:032x}", "steps": 3}
                if cursors.get(kind):
                    params["cursor"] = cursors[kind]
                start = time.perf_counter()
                response = client.get(f"/api/projects/{project_id}/{paths[kind]}", params=params)
                response.raise_for_status()
                page = response.json()
                ms = (time.perf_counter() - start) * 1000
                if kind == "counts":
                    assert page["accepted"] == ROWS
                elif kind == "capacity":
                    assert page["counts"]["attempts"] == page["counts"]["generations"] == ROWS
                    assert page["sessions"] == dict(observed=ROWS, missing_identity=0, open=None)
                elif kind == "usage":
                    assert page["total_tokens"] == ROWS * 600 and page["cost"]["priced"] == ROWS
                    detail = page["efficiency"]
                    assert detail["tokens"] == ROWS * 600 and len(detail["top_tasks"]) == 5
                    assert detail["top_projects"][0]["id"] == project_id
                    assert len(page["groups"]) == 100 and page["groups_truncated"]
                elif kind == "autonomy":
                    assert page["truncated"] and len(page["goals"]) == 200
                    assert page["summary"]["accepted_autonomous"] == 200
                    assert page["goals"][0]["run_id"] == f"{ROWS - 1:032x}"
                    assert sum(goal["tokens"] for goal in page["goals"]) == 200 * 600
                elif kind == "forecast":
                    assert page["truncated"] and page["step"]["samples"] == 200
                    assert page["step"]["median"] == page["step"]["p90"] == 600
                    assert page["expected"] == page["upper"] == 1800
                else:
                    assert len(page["items"]) == 50 and page["next_cursor"]
                if sample >= 0:
                    results[kind].append(ms)
                cursors[kind] = page.get("next_cursor")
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
            "target_ms": 1000 if kind in ("usage", "autonomy", "forecast") else TARGET,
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
        "results": summary,
    }
    print(json.dumps(result, indent=2))
    assert all(row["p95_ms"] < row["target_ms"] for row in summary.values())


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
        with ExitStack() as resources:
            if make_url(url).get_backend_name() == "mysql":
                engine, _ = connect(url)
                resources.callback(engine.dispose)
                guard = resources.enter_context(engine.connect())
                if guard.scalar(text("SELECT GET_LOCK('agensh_factory_test_reset', 300)")) != 1:
                    raise RuntimeError("Disposable MySQL schema already in use")
                resources.callback(guard.execute, text("SELECT RELEASE_LOCK('agensh_factory_test_reset')"))
            benchmark(settings, seed(settings))


if __name__ == "__main__":
    main()
