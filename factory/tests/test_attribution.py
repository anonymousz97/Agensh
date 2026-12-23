"""Real loopback proxy, deterministic provider response bodies and server-owned binding."""

import json
import runpy
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from agensh_factory.models import Attempt, Run, Task, Usage, identifier
from agensh_factory.telemetry import import_ledger, usage_report

PROXY = Path(__file__).parents[2] / "core/proxy"


@contextmanager
def serve(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:" + str(server.server_port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        payload = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.sent = json.loads(payload)
        if hasattr(self.server, "entered"):
            self.server.entered.set()
            self.server.release.wait(8)
        body = json.dumps(
            {
                "id": "response",
                "usage": getattr(self.server, "usage", {"input_tokens": 20, "output_tokens": 5}),
            }
        ).encode()
        self.send_response(getattr(self.server, "status", 200))
        self.send_header("Content-type", "application/json")
        self.send_header("Content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def proxy(tmp_path, monkeypatch, assignment=None, provider=None, **options):
    ledger = tmp_path / "proxy.jsonl"
    with serve(provider or ThreadingHTTPServer(("127.0.0.1", 0), Provider)) as upstream:
        monkeypatch.syspath_prepend(str(PROXY))
        monkeypatch.setenv("UPSTREAM", upstream)
        monkeypatch.setenv("UPSTREAM_USAGE_LOG", str(ledger))
        monkeypatch.delenv("UPSTREAM_AUTH_TOKEN", raising=False)
        monkeypatch.delenv("UPSTREAM_FACTORY_ASSIGNMENT", raising=False)
        for key, value in options.items():
            monkeypatch.setenv(key, str(value))
        if assignment:
            path = tmp_path / "server-assignment.json"
            path.write_text(json.dumps(assignment))
            monkeypatch.setenv("UPSTREAM_FACTORY_ASSIGNMENT", str(path))
        module = runpy.run_path(str(PROXY / "model_proxy.py"))
        server = module["ProxyServer"](("127.0.0.1", 0), module["Handler"])
        with serve(server) as address, httpx.Client(base_url=address, trust_env=False, timeout=10) as client:
            yield client, ledger


def register(sessions, pid):
    with sessions.begin() as db:
        run = Run(project_id=pid, name="isolated", checks=[], runtime="agensh")
        task = Task(project_id=pid, title="server-owned", criteria="test")
        db.add_all([run, task])
        db.flush()
        attempt = Attempt(
            project_id=pid,
            run_id=run.id,
            task_id=task.id,
            idempotency_key=identifier(),
            generation=identifier(),
            runtime="agensh",
            status="review",
        )
        db.add(attempt)
        db.flush()
        return {
            "project_id": pid,
            "task_id": task.id,
            "run_id": run.id,
            "attempt_id": attempt.id,
            "generation": attempt.generation,
        }


def test_proxy_generation_attribution_replay_and_forged_input(client, project, monkeypatch, tmp_path):
    pid = project["id"]
    sessions = client.app.state.sessions
    assignment = register(sessions, pid)
    successor = register(sessions, pid)
    with proxy(tmp_path, monkeypatch, assignment) as (http, path):
        result = http.post(
            "/v1/responses",
            headers={
                "Authorization": "Bearer local-proxy-final-evaluation",
                "X-Factory-Task": successor["task_id"],
            },
            json={"model": "model-1", "input": "MUST-NOT-APPEAR", "metadata": successor},
        )
        assert result.status_code == 200
        raw = json.loads(path.read_text())
        assert "MUST-NOT-APPEAR" not in path.read_text()
        assert (
            raw["factory"] == assignment
            and raw["agent"] != "final-evaluation"
            and len(raw["request_id"]) == 32
        )
        assert successor["task_id"] not in path.read_text()
        assert http.get("/usage").json()["team"]["input_tokens"] == 20
    # A late completion must stay on the original attempt after the next generation exists.
    with sessions.begin() as db:
        options = {"attempt_id": assignment["attempt_id"], "generation": assignment["generation"]}
        assert import_ledger(db, pid, path, "p1", **options) == 1
        assert import_ledger(db, pid, path, "p2", **options) == 0
        [row] = db.scalars(select(Usage)).all()
        assert row.attempt_id == assignment["attempt_id"] and row.generation == assignment["generation"]
        assert usage_report(db, pid, assignment["run_id"])["budget_tokens"] == 25
        assert usage_report(db, pid, successor["run_id"])["budget_tokens"] == 0
    with sessions.begin() as db, pytest.raises(ValueError):
        import_ledger(
            db, pid, path, "p1", attempt_id=successor["attempt_id"], generation=successor["generation"]
        )
    with path.open("a") as stream:
        stream.write(
            json.dumps({**raw, "factory": successor, "agent": "final-evaluation", "request_id": identifier()})
            + "\n"
        )
    with sessions.begin() as db:
        assert import_ledger(db, pid, path, "p1", **options) == 1
        report = usage_report(db, pid)
        assert report["budget_tokens"] == 50 and report["unattributed_requests"] == 1
        assert usage_report(db, pid, successor["run_id"])["requests"] == 0


def test_unbound_and_stale_metadata_cannot_name_an_attempt(client, project, tmp_path):
    sessions = client.app.state.sessions
    assignment = register(sessions, project["id"])
    path = tmp_path / "unbound.jsonl"
    path.write_text(
        json.dumps(
            {
                "factory": assignment,
                "attempt_id": assignment["attempt_id"],
                "usage": {"input_tokens": 5, "output_tokens": 1},
            }
        )
        + "\n"
    )
    with sessions.begin() as db:
        assert import_ledger(db, project["id"], path, "legacy") == 1
        row = db.scalar(select(Usage))
        assert not row.run_id and not row.attempt_id
    with sessions.begin() as db, pytest.raises(ValueError):
        import_ledger(
            db, project["id"], path, "stale", attempt_id=assignment["attempt_id"], generation="stale"
        )


def test_proxy_legacy_path_stays_compatible(tmp_path, monkeypatch):
    with proxy(tmp_path, monkeypatch) as (http, path):
        assert (
            http.post(
                "/v1/responses",
                headers={"Authorization": "Bearer local-proxy-worker1"},
                json={"model": "baseline", "input": "unit"},
            ).status_code
            == 200
        )
        raw = json.loads(path.read_text())
        assert raw["agent"] == "worker1" and "factory" not in raw and "request_id" not in raw
