"""Preflight runs on the host, never on a user-provided binary or model request."""

import json
import os
from types import SimpleNamespace

import pytest
from test_runs import create_run

from agensh_factory.db import connect
from agensh_factory.domain import Rejected
from agensh_factory.models import Project, Run


@pytest.fixture
def context(client, project, settings):
    row = create_run(client, project)
    engine, sessions = connect(settings.database_url)
    with sessions() as db:
        p, r = db.get(Project, project["id"]), db.get(Run, row["id"])
        r.delivery = "local"
    engine.dispose()
    return settings, p, r


def test_checks_are_inspected_without_executing(context, tmp_path):
    from agensh_factory.preflight import probe

    settings, project, run = context
    path = tmp_path / "danger"
    run.checks = [["touch", str(path)]]
    report = probe(*context)
    assert not path.exists()
    assert report["ok"] and report["source_sha"] == report["mirror_sha"]
    assert report["checks"] == 1 and report["disk_free_bytes"] > 0
    run.checks = []
    with pytest.raises(Rejected, match="acceptance"):
        probe(*context)
    run.checks = [["missing-binary"]]
    with pytest.raises(Rejected, match="executable"):
        probe(*context)


def test_codex_preflight_only_probes_login_and_version(context, monkeypatch):
    from agensh_factory import preflight

    _, _, run = context
    run.runtime = "agensh"
    monkeypatch.setattr(preflight.shutil, "which", lambda x: "/usr/bin/" + x)
    calls = []

    def call(args, *a, **kw):
        calls.append(args)
        assert args[1:] in (["--version"], ["login", "status"])
        return "codex-cli 0.180.0\nsecret=PRIVATE"

    monkeypatch.setattr(preflight, "output", call)
    result = preflight.probe(*context)
    assert "PRIVATE" not in json.dumps(result)
    assert len(calls) == 2 and result["harness_version"] == "codex-cli 0.180.0"
    monkeypatch.setattr(preflight, "output", lambda *a, **kw: "bad version")
    with pytest.raises(Rejected, match="version"):
        preflight.probe(*context)


def test_docker_reports_missing_host_inputs_and_unsafe_text(context, monkeypatch):
    from agensh_factory import preflight

    settings, project, run = context
    run.delivery = "gitea"
    monkeypatch.setattr(preflight, "output", lambda *a, **kw: "SECRET\nhttp://private:url@host")
    with pytest.raises(Rejected, match="Docker") as error:
        preflight.probe(*context)
    assert "SECRET" not in str(error.value)
    monkeypatch.setattr(preflight.shutil, "disk_usage", lambda path: SimpleNamespace(free=0))
    with pytest.raises(Rejected, match="disk"):
        preflight.probe(*context)


@pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="requires Docker host with images")
def test_docker_real_host_preflight(context):
    from agensh_factory.preflight import probe

    _, _, run = context
    run.delivery = "gitea"
    report = probe(*context)
    assert report["docker"]["gitea_image_id"].startswith("sha256:")
    assert report["docker"]["ci_image_id"].startswith("sha256:")
    assert report["docker"]["cpus"] > 0 and report["docker"]["memory_bytes"] > 0
