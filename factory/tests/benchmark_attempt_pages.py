"""Isolated local microbenchmark. Target: page(50) p95 <100 ms at 20k rows."""

import json
import platform
import statistics
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import insert

from agensh_factory.api import create_app
from agensh_factory.config import Settings
from agensh_factory.db import connect, migrate
from agensh_factory.models import Attempt, Project, Run, Task


def main():
    with tempfile.TemporaryDirectory(prefix="factory-pages-benchmark-") as directory:
        data = Path(directory)
        settings = Settings(
            data=data,
            database_url=f"sqlite:///{data / 'bench.db'}",
            repository_root=data,
            username="operator",
            password_hash=PasswordHash.recommended().hash("benchmark-only-123"),
            signing_key="benchmark-only-signing-key",
        )
        migrate(settings.database_url)
        engine, sessions = connect(settings.database_url)
        with sessions.begin() as db:
            project = Project(name="Benchmark", repository=str(data))
            db.add(project)
            db.flush()
            task = Task(project_id=project.id, title="History", criteria="fixture")
            db.add(task)
            run = Run(project_id=project.id, name="Benchmark", runtime="checks", checks=[])
            db.add(run)
            db.flush()
            db.execute(
                insert(Attempt),
                [
                    {
                        "id": f"{i:032x}",
                        "task_id": task.id,
                        "project_id": project.id,
                        "run_id": run.id,
                        "idempotency_key": f"fixture-{i}",
                        "runtime": "checks",
                        "status": "failed",
                        "created_at": 1700000000 + i // 5,
                    }
                    for i in range(20000)
                ],
            )
            project_id, run_id = project.id, run.id
        with TestClient(create_app(settings), headers={"x-factory-request": "1"}) as client:
            client.post(
                "/api/login", json={"username": "operator", "password": "benchmark-only-123"}
            ).raise_for_status()
            results = {}
            for scope, params in [("project", {"limit": 50}), ("run", {"limit": 50, "run_id": run_id})]:
                url = f"/api/projects/{project_id}/attempts/page"
                for _ in range(5):
                    client.get(url, params=params).raise_for_status()
                times = []
                cursor = None
                for _ in range(100):
                    start = time.perf_counter()
                    response = client.get(url, params={**params, **({"cursor": cursor} if cursor else {})})
                    response.raise_for_status()
                    body = response.json()
                    times.append((time.perf_counter() - start) * 1000)
                    cursor = body["next_cursor"]
                    assert len(body["items"]) == 50
                results[scope] = {
                    "p50_ms": round(statistics.median(times), 2),
                    "p95_ms": round(sorted(times)[94], 2),
                    "pages": 100,
                }
            report = {
                "dataset_rows": 20000,
                "page_size": 50,
                "workers": 1,
                "target_p95_ms": 100,
                "platform": platform.platform(),
                "python": platform.python_version(),
                "db": "SQLite WAL",
                "transport": "FastAPI TestClient serial",
                "results": results,
            }
            print(json.dumps(report, indent=2))
            assert all(v["p95_ms"] < 100 for v in results.values())
        engine.dispose()


if __name__ == "__main__":
    main()
