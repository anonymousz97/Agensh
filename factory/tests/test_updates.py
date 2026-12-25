from conftest import dispatch, task
from sqlalchemy import inspect

from agensh_factory.models import Attempt, Event, Run, Task


def test_task_page_joins_only_latest_attempt_and_dependency_status(client, project):
    path = "/api/projects/" + project["id"]
    required = task(client, project, title="Find_100%")
    child = task(client, project, title="Find_100X", dependencies=[required["id"]])
    pending = dispatch(client, project, required).json()
    page = client.get(path + "/tasks/page?with_delivery=true&limit=1").json()
    [visible] = page["items"]
    assert visible["id"] == child["id"] and visible["blocked_by"] == [required["id"]]
    filtered = client.get(path + "/tasks/page", params={"with_delivery": True, "search": "Find_100%"}).json()
    [match] = filtered["items"]
    assert match["delivery"]["id"] == pending["id"] and match["blocked_by"] == []
    assert (
        client.get(path + "/tasks/page", params={"search": "Find", "cursor": page["next_cursor"]}).status_code
        == 422
    )
    assert "delivery" not in client.get(path + "/tasks/page").json()["items"][0]
    with client.app.state.sessions.begin() as db:
        db.get(Attempt, pending["id"]).status = "failed"
        newer = Attempt(
            task_id=required["id"],
            project_id=project["id"],
            runtime="checks",
            idempotency_key="new-attempt",
            created_at=pending["created_at"] + 1,
        )
        db.add(newer)
        db.get(Task, required["id"]).status = "done"
    assert client.get(path + "/tasks/page?with_delivery=1").json()["items"][0]["blocked_by"] == [
        required["id"]
    ]
    assert dispatch(client, project, child).status_code == 409
    with client.app.state.sessions.begin() as db:
        db.get(Attempt, newer.id).status = "accepted"
        db.get(Task, required["id"]).accepted_attempt_id = newer.id
    rows = client.get(path + "/tasks/page?with_delivery=1").json()["items"]
    assert rows[0]["blocked_by"] == [] and rows[1]["delivery"]["id"] == newer.id


def test_sync_names_follow_each_attempt_without_replacing_task_titles(client, project, repository):
    path = "/api/projects/" + project["id"]
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    original = "Đồng bộ main · 123456789a"
    items = [task(client, project, title=original) for _ in range(5)]
    with client.app.state.sessions.begin() as db:
        first, second, outside = [
            Run(project_id=p["id"], name=name, runtime="checks", checks=[])
            for p, name in [(project, "Check toolbar"), (project, "Check titles"), (other, "Private run")]
        ]
        db.add_all([first, second, outside])
        db.flush()
        for i, run in enumerate([first, second, None, outside, first]):
            db.add(
                Attempt(
                    task_id=items[i]["id"],
                    project_id=project["id"],
                    run_id=run.id if run else None,
                    runtime="checks" if i == 4 else "sync",
                    workspace="checkout",
                    idempotency_key=f"example-sync-{i}",
                )
            )
    expected = dict(
        zip((item["id"] for item in items), [first.name, second.name, None, None, None], strict=True)
    )
    rows = client.get(path + "/tasks/page?with_delivery=true").json()["items"]
    assert {r["id"]: r["delivery"].get("sync_run_name") for r in rows} == expected
    assert all(r["title"] == original for r in rows)
    recent = client.get(path + "/attempts/page?with_task_title=true").json()["items"]
    live = client.get(
        path + "/attempts/live", params={"ids": [r["id"] for r in recent], "with_task_title": True}
    )
    for attempts in (recent, live.json(), client.get(path + "/git/worktrees").json()["items"]):
        assert {a["task_id"]: a.get("sync_run_name") for a in attempts} == expected
    assert all(a["task_title"] == original for a in recent)
    stages = client.get(path + "/progress/page").json()["items"]
    assert {r["id"]: r.get("sync_run_name") for r in stages} == expected
    assert "Private run" not in str(rows + stages + recent)


def test_poll_by_attempt_ids_and_selected_run_cannot_cross_scope(client, project, repository):
    path = "/api/projects/" + project["id"]
    other = client.post("/api/projects", json={"name": "other", "repository": str(repository)}).json()
    a = dispatch(client, project, task(client, project)).json()
    with client.app.state.sessions.begin() as db:
        run = Run(project_id=project["id"], name="history", runtime="checks", checks=[])
        outside = Run(project_id=other["id"], name="outside", runtime="checks", checks=[])
        db.add_all([run, outside])
        db.flush()
        b = Attempt(
            task_id=a["task_id"],
            project_id=project["id"],
            run_id=run.id,
            runtime="checks",
            idempotency_key="poll-by-id",
        )
        db.add(b)
    assert client.get(path + "/runs/" + run.id).json()["used_tokens"] == 0
    assert client.get(path + "/runs/" + outside.id).status_code == 409
    ids = [b.id, a["id"]]
    active = client.get(path + "/attempts/live", params={"ids": ids, "run_id": run.id})
    assert active.status_code == 200 and [i["id"] for i in active.json()] == [b.id]
    assert client.get(path + "/attempts/live", params={"ids": ids, "run_id": outside.id}).status_code == 409
    assert client.get("/api/projects/" + other["id"] + "/attempts/live", params={"ids": ids}).json() == []
    assert client.get(path + "/attempts/live", params={"ids": ids * 51}).status_code == 422


def test_history_uses_scope_indexes(client):
    with client.app.state.sessions() as db:
        schema = inspect(db.get_bind())
        assert any(
            i["column_names"] == ["project_id", "kind", "created_at", "id"]
            for i in schema.get_indexes("events")
        )
        for model in (Task, Run, Event):
            assert any(
                i["column_names"] == ["project_id", "created_at", "id"]
                for i in schema.get_indexes(model.__tablename__)
            )
        assert any(
            i["column_names"] == ["task_id", "created_at", "id"] for i in schema.get_indexes("attempts")
        )
