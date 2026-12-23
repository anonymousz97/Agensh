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
