import time

from conftest import task

from agensh_factory.models import Attempt, Delivery, Run, Task


def seed_pipeline(client, project):
    pid = project["id"]
    root = f"/api/projects/{pid}"
    active = task(client, project, title="CI checks")
    child = task(client, project, title="Release", dependencies=[active["id"]])
    done = task(client, project, title="Accepted")
    broken = task(client, project, title="Lost approval")
    now = time.time()
    with client.app.state.sessions.begin() as db:
        runs = [Run(project_id=pid, name=name, runtime="agensh", checks=[]) for name in ["old", "new"]]
        db.add_all(runs)
        db.flush()
        sha = "a" * 40
        for i, (item, status, run) in enumerate(
            [
                (active, "failed", runs[0]),
                (active, "review", runs[1]),
                (done, "rejected", runs[0]),
                (done, "accepted", runs[0]),
                (broken, "accepted", runs[0]),
            ]
        ):
            # Same created_at, explicitly ordered IDs pin the tie-break.
            db.add(
                Attempt(
                    id=f"{i + 1:032x}",
                    task_id=item["id"],
                    project_id=pid,
                    run_id=run.id,
                    status=status,
                    runtime="agensh",
                    created_at=now,
                    idempotency_key=str(i),
                    head_sha=sha,
                    base_sha="b" * 40,
                    checks=[
                        {
                            "exit_code": 0,
                            "head_sha": sha if item != active else "b" * 40,
                            "output": "DO NOT INCLUDE",
                            "command": ["python3"],
                        }
                    ],
                    review={"actor": "boss", "head_sha": sha if item != broken else "c" * 40}
                    if status == "accepted"
                    else None,
                )
            )
        db.flush()
        db.add(
            Delivery(
                project_id=pid,
                attempt_id=f"{2:032x}",
                run_id=runs[1].id,
                pull=5,
                generation="worker",
                base_sha="b" * 40,
                head_sha=sha,
                state="review",
            )
        )
        for i, item in enumerate([active, done, broken]):
            row = db.get(Task, item["id"])
            row.status = "review" if not i else "done"
            if i == 1:
                row.accepted_attempt_id = f"{4:032x}"
            row.created_at = now - 100
            row.updated_at = now
    return root, runs, child


def test_progress_is_per_task_and_acceptance_requires_evidence(client, project):
    root, runs, child = seed_pipeline(client, project)
    result = client.get(root + "/progress").json()
    assert result["accepted"] == 1 and result["total"] == 4
    assert result["counts"] == {"backlog": 1, "review": 1, "done": 1, "unverified": 1}
    assert result["accepted_24h"] == 1 and round(result["mean_lead_seconds"]) == 100
    assert result["coverage"] == "partial"
    old = client.get(root + "/progress", params={"run_id": runs[0].id}).json()
    assert old["counts"] == {"unverified": 1, "done": 1, "failed": 1}
    assert old["total"] == 3 and old["accepted"] == 1
    fresh = client.get(root + "/progress", params={"run_id": runs[1].id}).json()
    assert fresh["counts"] == {"review": 1} and fresh["mean_lead_seconds"] is None
    assert client.get(root + "/progress?run_id=").status_code == 422


def test_progress_rows_preserve_run_and_check_revision(client, project, repository):
    root, runs, child = seed_pipeline(client, project)
    url = root + "/progress/page"
    first = client.get(url, params={"limit": 1})
    assert first.status_code == 200
    [blocked] = first.json()["items"]
    assert blocked["id"] == child["id"]
    assert blocked["blocked_by"][0]["title"] == "CI checks"
    cursor = first.json()["next_cursor"]
    second = client.get(url, params={"cursor": cursor})
    assert "DO NOT INCLUDE" not in second.text
    assert len(second.json()["items"]) == 3 and second.json()["next_cursor"] is None
    [review] = client.get(url, params={"status": "review"}).json()["items"]
    assert review["pull"] == 5 and review["checks"] == {"passed": 0, "total": 1, "stale": 1}
    assert review["attempt_id"] == f"{2:032x}"
    rows = client.get(url, params={"run_id": runs[0].id}).json()["items"]
    assert len(rows) == 3
    assert next(row for row in rows if row["title"] == "CI checks")["attempt_id"] == f"{1:032x}"
    approved = next(row for row in rows if row["status"] == "done")
    assert approved["reviewer"] == "boss" and approved["attempt_count"] == 2
    assert approved["checks"]["passed"] == 1
    for extra in [{"status": "review"}, {"run_id": runs[0].id}, {"cursor": cursor + "z"}]:
        assert client.get(url, params={"cursor": cursor, **extra}).status_code == 422
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    other_url = "/api/projects/" + other["id"] + "/progress/page"
    assert client.get(other_url, params={"cursor": cursor}).status_code == 422
    assert client.get(other_url, params={"run_id": runs[0].id}).status_code == 409
    assert client.get(url + "?status=bogus").status_code == 422
    assert client.get(url + "?limit=101").status_code == 422


def test_upgrade_only_links_accepted_revisions_with_current_evidence(client, project, settings):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    root, runs, _ = seed_pipeline(client, project)
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).parents[1] / "src/agensh_factory/migrations")
    )
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    command.downgrade(config, "0014")
    command.upgrade(config, "head")
    with client.app.state.sessions() as db:
        actual = dict(db.execute(text("select title,accepted_attempt_id from tasks")).all())
        assert actual["Accepted"] == f"{4:032x}"
        assert actual["Lost approval"] is None
        assert [key for key, value in actual.items() if value] == ["Accepted"]
    assert client.get(root + "/progress").json()["accepted"] == 1
    # A legacy Gitea run without a confirmed receipt cannot become approved on upgrade.
    with client.app.state.sessions.begin() as db:
        db.get(Run, runs[0].id).delivery = "gitea"
    command.downgrade(config, "0014")
    command.upgrade(config, "head")
    with client.app.state.sessions() as db:
        assert db.scalar(text("select count(accepted_attempt_id) from tasks")) == 0
