"""Opt-in paid smoke. Kill the runner after it grants a real native Codex turn."""

import json
import os
import signal

import pytest
from conftest import task
from process_host import Host, gone, kill, until, wait_gone
from test_runs import action, create_run, dispatch_run, latest


@pytest.mark.skipif(os.environ.get("FACTORY_LIVE_CODEX") != "1", reason="requires a real logged-in Codex CLI")
def test_recover_live_codex_after_sigkill(settings, client, project, repository):
    if not settings.database_url.startswith("sqlite:"):
        pytest.skip("only one paid run, using disposable SQLite")
    host = Host(settings)
    root = f"/api/projects/{project['id']}"
    run = create_run(
        client,
        project,
        runtime="agensh",
        model="gpt-6.2-sol",
        auto_recover=True,
        timeout=150,
        duration=280,
        token_limit=250000,
        reservation_tokens=20000,
        on_exhaustion="stop",
    )
    item = task(
        client,
        project,
        title="Write a restart marker",
        description="Disposable tiny test repository. Read README.md, then add a file recovered.txt containing one line 'ok'. Do not commit or change anything else. No network, agents or tools outside the repository. Finish promptly.",
        criteria="recovered.txt contains only ok on its own line.",
    )
    queued = dispatch_run(client, project, run, item).json()
    assert action(client, project, run, "start").status_code == 202
    attempt = queued["id"]
    path = root + "/attempts/" + attempt
    directory = settings.data / "attempts" / attempt

    def events(kind):
        return [
            row
            for row in client.get(root + "/events").json()
            if row["kind"] == kind and row["attempt_id"] == attempt
        ]

    def view():
        return client.get(path).json()

    def granted():
        current = latest(client, project, run)
        assert current["state"] != "failed", current["reason"]
        assert view()["status"] in ("running", "queued")
        return events("attempt.granted")

    pid = None
    try:
        with host.worker() as process:
            [grant] = until(granted, 90)
            info = host.metadata(attempt)
            assert info["phase"] == "agent-acp" and grant["detail"]["generation"] == info["generation"]
            pid = info["pid"]
            assert not gone(pid)
            kill(process)
        with host.worker() as replacement:
            until(lambda: view()["status"] == "unknown")
            assert dispatch_run(client, project, run, item).json()["id"] == attempt
            wait_gone(pid, 185)
            pid = None
            native = json.loads((directory / "acp" / "receipt.json").read_text())
            assert native["state"] == "completed" and native["native_session"] == view()["native_session"]
            assert native["generation"] == info["generation"]
            assert (directory / "work" / "recovered.txt").read_text().strip() == "ok"
            assert not (repository / "recovered.txt").exists()
            assert host.recover(attempt).returncode == 0
            result = view()
            assert result["status"] == "failed" and result["head_sha"] is None
            assert client.get(root + "/progress").json()["accepted"] == 0
            assert not events("attempt.requeued")
            assert len(events("session.begin")) == len(events("attempt.granted")) == 1
            [recovery] = events("attempt.recovered")
            assert recovery["detail"]["receiver"] == "completed"
            assert recovery["detail"]["generation"] == native["generation"]
            report = client.get(root + "/usage", params={"attempt_id": attempt}).json()
            assert report["budget_tokens"] > 0 and report["coverage"] == "measured"
            assert host.recover(attempt).returncode != 0
            assert client.get(root + "/usage").json()["budget_tokens"] == report["budget_tokens"]
            assert len(client.get(root + "/attempts").json()) == 1 and replacement.poll() is None
            current = latest(client, project, run)
            assert action(client, project, current, "stop").is_success
            until(lambda: latest(client, project, run)["state"] == "stopped")
            print(
                json.dumps(
                    dict(
                        run=run["id"],
                        attempt=attempt,
                        generation=info["generation"],
                        events=recovery["detail"]["events_imported"],
                        tokens=report["budget_tokens"],
                        requests=report["measured_requests"],
                        models=sorted({g["model"] for g in report["groups"]}),
                        status=result["status"],
                    )
                )
            )
    finally:
        if pid and not gone(pid):
            os.killpg(pid, signal.SIGTERM)
            try:
                wait_gone(pid, 10)
            except AssertionError:
                if not gone(pid):
                    os.killpg(pid, signal.SIGKILL)
                    wait_gone(pid)
