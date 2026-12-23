from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from threading import Event

import pytest
from test_attribution import Provider, proxy

from agensh_factory.models import identifier


def context():
    return {key: identifier() for key in ("project_id", "task_id", "run_id", "attempt_id", "generation")}


def options(**kw):
    return (
        dict(
            UPSTREAM_FACTORY_REQUEST_RESERVE=60,
            UPSTREAM_FACTORY_CONCURRENCY=2,
            UPSTREAM_MAX_OUTPUT_TOKENS=15,
            UPSTREAM_MAX_MODEL_TOKENS=100,
            UPSTREAM_RETRY_ATTEMPTS=1,
        )
        | kw
    )


def post(http, **payload):
    return http.post("/v1/responses", json={"model": "sample", "input": "hi", **payload})


def test_admission_serializes_reservations_and_reload(tmp_path, monkeypatch):
    binding = context()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    server.entered, server.release = Event(), Event()
    with (
        proxy(tmp_path, monkeypatch, binding, provider=server, **options()) as (http, path),
        ThreadPoolExecutor(1) as pool,
    ):
        first = pool.submit(post, http)
        try:
            assert server.entered.wait(5)
            budget = http.get("/usage").json()["admission"]
            assert budget["reserved_tokens"] == 60 and budget["in_flight"] == 1
            refused = post(http)
            assert refused.status_code == 429 and "budget_reserved" in refused.text
        finally:
            server.release.set()
        assert first.result().status_code == 200
        assert post(http, max_output_tokens=250).status_code == 200 and server.sent["max_output_tokens"] == 15
        assert http.get("/usage").json()["admission"]["reserved_tokens"] == 0
        assert post(http).status_code == 429
        assert len(path.read_text().splitlines()) == 2
    with proxy(tmp_path, monkeypatch, binding, **options()) as (http, _):
        assert post(http).status_code == 429
        assert http.get("/usage").json()["team"]["input_tokens"] == 40


def test_concurrency_release_after_failure_and_unmetered_response(tmp_path, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    server.entered, server.release = Event(), Event()
    server.status, server.usage = 503, None
    opts = options(UPSTREAM_FACTORY_CONCURRENCY=1, UPSTREAM_MAX_MODEL_TOKENS=10000)
    with (
        proxy(tmp_path, monkeypatch, context(), provider=server, **opts) as (http, _),
        ThreadPoolExecutor(1) as pool,
    ):
        first = pool.submit(post, http)
        try:
            assert server.entered.wait(5)
            response = post(http)
            assert response.status_code == 429 and "concurrency_limit" in response.text
        finally:
            server.release.set()
        assert first.result().status_code >= 500
        server.status = 200
        assert post(http).status_code == 200
        result = http.get("/usage").json()
        assert result["team"]["errors"] == 1 and result["team"]["without_usage"] == 1
        assert result["admission"]["in_flight"] == 0 and result["admission"]["mode"] == "soft"


def test_factory_limits_apply_to_supported_routes_and_refuse_unbounded_shapes(tmp_path, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    opts = options(UPSTREAM_MAX_MODEL_TOKENS=2000, UPSTREAM_RAW_ROUTES=1)
    with proxy(tmp_path, monkeypatch, context(), provider=server, **opts) as (http, _):
        assert post(http, max_output_tokens=True).status_code == 400
        assert post(http, max_output_tokens="raw").status_code == 400
        assert http.post("/raw/v1/responses", json={}).status_code == 404
        for path, key in [
            ("chat/completions", "max_completion_tokens"),
            ("messages", "max_tokens"),
            ("responses", "max_output_tokens"),
        ]:
            assert http.post("/v1/" + path, json={"model": "demo", key: 200}).status_code == 200
            assert server.sent[key] == 15
        assert http.post("/v1/chat/completions", json={"n": 3, "model": "demo"}).status_code == 400


def test_no_reservations_without_an_assignment(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="assignment"), proxy(tmp_path, monkeypatch, **options()):
        pytest.fail("unbound factory request gate unexpectedly started")


def test_restart_holds_until_expiration_and_rejects_mixed_generation(tmp_path, monkeypatch):
    import json
    import time

    binding = context()
    private = tmp_path / "proxy.jsonl.holds"
    private.mkdir()
    key = private / identifier()
    hold = {"generation": binding["generation"], "reserve": 60, "deadline": time.time() + 100}
    key.write_text(json.dumps(hold))
    with proxy(tmp_path, monkeypatch, binding, **options()) as (http, _):
        assert post(http).status_code == 429
        assert http.get("/usage").json()["admission"]["uncertain"] == 1
    key.write_text(json.dumps({**hold, "deadline": time.time() - 1}))
    with proxy(tmp_path, monkeypatch, binding, **options()) as (http, _):
        assert post(http).status_code == 200
        assert not key.exists()
    with pytest.raises(ValueError, match="assignment"), proxy(tmp_path, monkeypatch, context(), **options()):
        pytest.fail("A different assignment inherited the previous generation's ledger")
