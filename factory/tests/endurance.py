"""Exercise real HTTP, Git, SQLite and worker processes on two disposable repositories."""

import argparse
import json
import secrets
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from process_host import Host, kill, until
from pwdlib import PasswordHash

from agensh_factory.config import Settings
from agensh_factory.db import migrate
from agensh_factory.gitops import git


def create(client, folder, name):
    repo = folder / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@localhost")
    git(repo, "config", "user.name", "Endurance")
    (repo / "value").write_text(name)
    git(repo, "add", "value")
    git(repo, "commit", "-qm", "baseline")
    # Emulate a check that outlives a scheduler tick. A wrong checkout must fail.
    command = [
        sys.executable,
        "-I",
        "-c",
        "from pathlib import Path; import sys,time; time.sleep(2); "
        "assert Path('value').read_text()==sys.argv[1]; print(sys.argv[1])",
        name,
    ]
    p = client.post("/api/projects", json=dict(name=name, repository=str(repo), checks=[command]))
    return f"/api/projects/{p.raise_for_status().json()['id']}", repo


def run_state(client, root, run_id):
    rows = client.get(root + "/runs").raise_for_status().json()
    return next(r for r in rows if r["id"] == run_id)


def transition(client, root, run_id, action, expected):
    run = run_state(client, root, run_id)
    command = dict(action=action, version=run["version"], idempotency_key=f"endurance-{action}")
    client.post(root + "/runs/" + run_id + "/commands", json=command).raise_for_status()
    until(lambda: run_state(client, root, run_id)["state"] == expected)


def start_run(client, root):
    record = dict(name="Endurance", runtime="checks", duration=604800, timeout=90, auto_recover=True)
    result = client.post(root + "/runs", json=record).raise_for_status().json()
    transition(client, root, result["id"], "start", "running")
    return result["id"]


def request(client, root, repo, number, run_id):
    key = f"delivery-{number}"
    if number % 2 == 1:
        (repo / "cycle").write_text(str(number))
        git(repo, "add", "cycle")
        git(repo, "commit", "-qm", key)
        revisions = client.get(root + "/source").raise_for_status().json()
        assert not revisions["integrated"]
        return root + "/sync", dict(
            source_sha=revisions["source_sha"],
            base_sha=revisions["base_sha"],
            idempotency_key=key,
            run_id=run_id,
        )
    task = client.post(root + "/tasks", json=dict(title=key, criteria="Validate this checkout"))
    value = task.raise_for_status().json()
    return root + "/tasks/" + value["id"] + "/dispatch", dict(
        runtime="checks", version=value["version"], idempotency_key=key, run_id=run_id
    )


def submit(client, request):
    url, body = request
    return client.post(url, json=body).raise_for_status().json()["id"]


def review(client, root, repo, aid):
    url = root + "/attempts/" + aid

    def finished():
        row = client.get(url).raise_for_status().json()
        if row["status"] not in ("running", "queued"):
            assert row["status"] == "review", (row["status"], row["error"])
            return row

    row = until(finished, 90)
    head = git(repo, "rev-parse", "HEAD")
    assert row["head_sha"] == head and row["generation"] and not row["native_session"]
    evidence = client.get(url + "/evidence").raise_for_status().json()
    [check] = evidence["checks"]
    assert check["head_sha"] == head and check["exit_code"] == 0 and check["trust"] == "runner"
    detail = client.get(url + "/evidence/" + check["id"]).raise_for_status().json()
    assert detail["text"] == repo.name
    payload = dict(reason="Test-only acceptance inside disposable mirror", head_sha=head)
    assert client.post(url + "/accept", json=payload).raise_for_status().json()["status"] == "accepted"
    assert client.get(root + "/source").raise_for_status().json()["base_sha"] == head
    assert not git(repo, "status", "--porcelain")
    return row


def audit(database, cycles):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert not db.execute("pragma foreign_key_check").fetchall()
        assert db.execute("select count(*) from usage").fetchone() == (0,)
        assert db.execute(
            """select count(*) from attempts a join runs r on a.run_id=r.id
               where a.project_id=r.project_id and r.auto_recover=1"""
        ).fetchone() == (cycles * 2,)
        expected = cycles * 2
        assert (
            db.execute(
                "select count(*),count(distinct generation),count(distinct task_id) from attempts"
            ).fetchone()
            == (expected,) * 3
        )
        assert db.execute(
            "select count(*) from attempts where status='accepted' and slot is null"
        ).fetchone() == (expected,)
        for kind in ("session.begin", "attempt.received", "session.end", "delivery.accepted"):
            assert db.execute(
                "select count(*),count(distinct attempt_id) from events where kind=?", (kind,)
            ).fetchone() == (expected, expected)


def exercise(*, seconds, interval, restart_every):
    if not __debug__:
        raise RuntimeError("Endurance requires assertions enabled")
    if not (0 <= seconds <= 604800 and 0 <= interval <= 3600 and restart_every >= 1):
        raise ValueError("Choose a valid time window and restart interval")
    with tempfile.TemporaryDirectory(prefix="factory-endurance-") as tmp:
        folder = Path(tmp).resolve()
        data = folder / "state"
        data.mkdir(mode=0o700)
        repos = folder / "repos"
        repos.mkdir()
        password = secrets.token_urlsafe(30)
        database = data / "factory.db"
        settings = Settings(
            data=data,
            database_url=f"sqlite:///{database}",
            repository_root=repos,
            username="operator",
            password_hash=PasswordHash.recommended().hash(password),
            signing_key=secrets.token_urlsafe(32),
            max_workers=2,
        )
        migrate(settings.database_url)
        host = Host(settings)
        host.env.update(FACTORY_CODEX_BINARY="", FACTORY_AGY_BINARY="")
        start = time.monotonic()
        projects, batch, ids = [], [], []
        cycles = overlaps = restarts = runs = 0
        run_ids = {}
        slowest = 0
        done = False
        while True:
            boot = time.time()
            with host.api(password=password) as (api, client), host.worker() as worker:
                session = time.monotonic()
                until(
                    lambda boot=boot: (
                        (client.get("/api/system").raise_for_status().json()["runner_heartbeat"] or 0) >= boot
                    )
                )
                if not projects:
                    projects = [create(client, repos, name) for name in ("north", "south")]
                    run_ids = {root: start_run(client, root) for root, _ in projects}
                    runs += len(projects)
                else:
                    assert ids == [submit(client, item) for item in batch]
                    assert client.get("/api/system").raise_for_status().json()["unknown_attempts"] == 0
                    for root, _ in projects:
                        assert client.get(root + "/progress").raise_for_status().json()["accepted"] == cycles
                    audit(database, cycles)
                    for root, run_id in list(run_ids.items()):
                        run = run_state(client, root, run_id)
                        assert run["state"] == "running"
                        if done or time.time() - run["started_at"] > run["duration"] - 18000:
                            transition(client, root, run_id, "stop", "stopped")
                            if not done:
                                run_ids[root] = start_run(client, root)
                                runs += 1
                    if done:
                        break
                while True:
                    started = time.monotonic()
                    assert api.poll() is worker.poll() is None
                    batch = [
                        request(client, root, repo, cycles + 1, run_ids[root]) for root, repo in projects
                    ]
                    ids = [submit(client, item) for item in batch]
                    assert ids == [submit(client, item) for item in batch]
                    a, b = [review(client, *p, aid) for p, aid in zip(projects, ids, strict=True)]
                    assert a["head_sha"] != b["head_sha"]
                    assert a["generation"] != b["generation"]
                    assert [a["run_id"], b["run_id"]] == list(run_ids.values())
                    overlaps += int(max(a["started_at"], b["started_at"]) < min(a["ended_at"], b["ended_at"]))
                    cycles += 1
                    now = time.monotonic()
                    slowest = max(slowest, now - started)
                    done = now - start >= seconds
                    restart = done or cycles % restart_every == 0 or now - session >= 10800
                    if restart:
                        # Kill only these disposable, idle processes with no active receivers.
                        kill(worker)
                        kill(api)
                        restarts += 1
                        break
                    assert ids == [submit(client, item) for item in batch]
                    if cycles % 10 == 0:
                        print(
                            json.dumps(dict(cycles=cycles, overlaps=overlaps, elapsed=round(now - start))),
                            flush=True,
                        )
                    time.sleep(min(interval, max(0, seconds - (now - start))))
        assert overlaps, "Two worker slots never made progress together"
        return dict(
            projects=len(projects),
            runs=runs,
            seconds=round(time.monotonic() - start, 2),
            cycles=cycles,
            accepted=cycles * 2,
            replays=cycles * 4,
            generations=cycles * 2,
            overlaps=overlaps,
            restarts=restarts,
            model_tokens=0,
            slowest=round(slowest, 2),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=3600)
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--restart-every", type=int, default=60)
    print(json.dumps(exercise(**vars(parser.parse_args()))))
