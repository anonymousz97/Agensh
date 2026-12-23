"""Kill only the disposable API and worker. A real check survives the supervisor."""

import json

from conftest import dispatch, task
from process_host import Host, gone, kill, until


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
                until(lambda: gone(metadata["pid"]))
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
