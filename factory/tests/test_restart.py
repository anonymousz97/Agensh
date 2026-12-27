"""Kill only the disposable API and worker. A real check survives the supervisor."""

import json
import os

import pytest
from conftest import dispatch, task
from process_host import Host, gone, kill, until, wait_gone


def test_wait_for_exit_only_accepts_a_missing_process_group(monkeypatch):
    probes = iter([PermissionError(), None, ProcessLookupError()])

    def probe(pid, signal):
        assert (pid, signal) == (1234, 0)
        result = next(probes)
        if result:
            raise result

    monkeypatch.setattr(os, "killpg", probe)
    wait_gone(1234)
    assert next(probes, "done") == "done"

    def denied(pid, signal):
        raise PermissionError

    monkeypatch.setattr(os, "killpg", denied)
    with pytest.raises(AssertionError, match="Timed out"):
        wait_gone(1234, timeout=0.05)
    with pytest.raises(PermissionError):
        gone(1234)


def test_api_and_runner_crash_recovery(settings, client, project, repository, tmp_path):
    host = Host(settings)
    release = tmp_path / "allow_exit"
    other = client.post(
        "/api/projects",
        json={"name": "Other project", "repository": str(repository), "checks": [["python3", "-V"]]},
    ).json()
    root = "/api/projects/" + project["id"]
    command = [
        "python3",
        "-c",
        "import time,pathlib\nprint('started', flush=True)\nfor n in range(400):\n if pathlib.Path("
        + repr(str(release))
        + ").is_file(): break\n time.sleep(0.2)",
    ]
    assert client.put(root + "/checks", json={"checks": [command]}).status_code == 200
    item = task(client, project)
    with host.api() as (api, web):
        cmd = dispatch(web, project, item).json()
        kill(api)
    attempt = cmd["id"]
    path = root + "/attempts/" + attempt
    check = host.data / "attempts" / attempt / "check-0.log"
    try:
        with host.api() as (_, web):
            assert dispatch(web, project, item).json()["id"] == attempt
            with host.worker() as worker:
                until(lambda: check.exists() and "started" in check.read_text())
                metadata = host.metadata(attempt)
                assert metadata["phase"] == "check-0"
                kill(worker)
            with host.worker() as replacement:
                until(lambda: web.get(path).json()["status"] == "unknown")
                assert not gone(metadata["pid"])
                assert dispatch(web, project, item).json()["id"] == attempt
                refused = host.recover(attempt)
                assert refused.returncode and "still alive" in refused.stderr
                another = dispatch(web, other, task(web, other), key="other-assignment-1").json()
                until(
                    lambda: (
                        web.get(f"/api/projects/{other['id']}/attempts/{another['id']}").json()["status"]
                        == "review"
                    )
                )
                assert web.get(path).json()["status"] == "unknown"
                release.touch()
                wait_gone(metadata["pid"])
                assert host.recover(attempt).returncode == 0
                assert web.get(path).json()["status"] == "failed"
                assert host.recover(attempt).returncode != 0
                events = web.get(root + "/events").json()
                kinds = [e["kind"] for e in events if e["attempt_id"] == attempt]
                for key in ("session.begin", "attempt.received", "attempt.unknown", "attempt.recovered"):
                    assert kinds.count(key) == 1
                assert len(web.get(root + "/attempts").json()) == 1
                assert check.read_text() == "started\n"
                assert replacement.poll() is None
                [current] = web.get(root + "/tasks").json()
                retry = dispatch(web, project, current, key="fresh-explicit-retry").json()
                assert retry["id"] != attempt
                view = root + "/attempts/" + retry["id"]
                until(lambda: web.get(view).json()["status"] == "review")
                assert web.get(view).json()["generation"] != metadata["generation"]
                assert (
                    json.loads((check.parent / "execution.receipt").read_text())["generation"]
                    == metadata["generation"]
                )
    finally:
        release.touch()


def test_worker_crash_keeps_filtered_check_snapshot(settings, client, project, tmp_path):
    host = Host(settings)
    host.env["FACTORY_CODEX_BINARY"] = str(tmp_path / "unused-codex")
    release = tmp_path / "allow-check-to-finish"
    command = [
        "python3",
        "-c",
        "import time\nfrom pathlib import Path\n"
        "print('started\\nAuthorization: Bearer never-persist-this-value', flush=True)\n"
        f"while not Path({str(release)!r}).exists(): time.sleep(0.02)\n",
    ]
    root = "/api/projects/" + project["id"]
    client.put(root + "/checks", json={"checks": [command]}).raise_for_status()
    item = task(client, project)
    attempt = dispatch(client, project, item).raise_for_status().json()["id"]
    view = root + "/attempts/" + attempt
    log = settings.data / "attempts" / attempt / "check-0.log"
    try:
        with host.worker() as worker:
            until(lambda: log.is_file() and "started" in log.read_text())
            assert log.read_text() == "started\n[redacted]\n"
            process = host.metadata(attempt)
            assert process["phase"] == "check-0"
            kill(worker)
        with host.worker():
            until(lambda: client.get(view).raise_for_status().json()["status"] == "unknown")
            assert not gone(process["pid"])
            assert host.recover(attempt).returncode != 0
            release.touch()
            wait_gone(process["pid"])
            assert host.recover(attempt).returncode == 0
            row = client.get(view).raise_for_status().json()
            assert row["status"] == "failed" and not row["checks"]
            assert log.read_text() == "started\n[redacted]\n"
    finally:
        release.touch()
