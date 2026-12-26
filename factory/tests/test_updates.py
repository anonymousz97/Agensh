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


def test_task_search_filters_the_project_before_paging(client, project, repository):
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    path = f"/api/projects/{project['id']}/tasks/page"
    with client.app.state.sessions.begin() as db:
        oldest = Task(
            project_id=project["id"],
            title="Kiểm tra backlog",
            criteria="Preserve review criteria",
            created_at=1,
        )
        db.add(oldest)
        db.add_all(
            Task(project_id=project["id"], title=f"Newer task {i}", criteria="Check", created_at=i + 2)
            for i in range(50)
        )
        db.add(Task(project_id=other["id"], title=oldest.title, criteria="Check"))
        db.flush()
        task_id = oldest.id

    params = {"with_delivery": True, "deliverables_only": True, "with_agent": True}
    first = client.get(path, params=params).json()
    assert first["next_cursor"] and all(row["id"] != task_id for row in first["items"])
    for search in ("tra backlog", task_id[:8]):
        result = client.get(path, params=params | {"search": search, "status": "backlog"}).json()
        [match] = result["items"]
        assert match["id"] == task_id
        assert match["criteria"] == "Preserve review criteria"
        assert result["next_cursor"] is None
    assert client.get(path, params=params | {"search": "tra backlog", "status": "done"}).json() == {
        "items": [],
        "next_cursor": None,
    }


def test_task_search_matches_only_the_displayed_sync_run_name(client, project, repository):
    project_id = project["id"]
    path = f"/api/projects/{project_id}/tasks/page"
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    display_name = "Rà soát_100% / A+B"
    with client.app.state.sessions.begin() as db:
        current, older, wildcard, outside = [
            Run(project_id=owner, name=name, runtime="checks", checks=[])
            for owner, name in [
                (project_id, display_name),
                (project_id, "Tên lần đồng bộ cũ"),
                (project_id, "Rà soátX100Y / A+B"),
                (other["id"], display_name),
            ]
        ]
        db.add_all([current, older, wildcard, outside])
        db.flush()
        first, second, failed, ordinary, stale, lookalike, foreign_run, foreign_task = [
            Task(
                project_id=owner,
                title=f"Task {index}",
                criteria="Check",
                status=status,
                created_at=index + 1,
            )
            for index, (owner, status) in enumerate(
                [(project_id, "backlog")] * 2
                + [(project_id, "failed")]
                + [(project_id, "backlog")] * 4
                + [(other["id"], "backlog")]
            )
        ]
        db.add_all([first, second, failed, ordinary, stale, lookalike, foreign_run, foreign_task])
        db.flush()
        for index, (item, run, runtime) in enumerate(
            [
                (first, older, "sync"),
                (first, current, "sync"),
                (second, current, "sync"),
                (failed, current, "sync"),
                (ordinary, current, "checks"),
                (stale, current, "sync"),
                (stale, older, "sync"),
                (lookalike, wildcard, "sync"),
                (foreign_run, outside, "sync"),
                (foreign_task, outside, "sync"),
            ]
        ):
            db.add(
                Attempt(
                    task_id=item.id,
                    project_id=item.project_id,
                    run_id=run.id,
                    runtime=runtime,
                    idempotency_key=f"search-sync-{index}",
                    created_at=index + 1,
                )
            )

    params = {"with_delivery": True, "deliverables_only": True, "status": "backlog", "limit": 1}
    query = params | {"search": display_name}
    page = client.get(path, params=query).json()
    [match] = page["items"]
    assert match["id"] == second.id
    assert match["delivery"]["sync_run_name"] == display_name
    assert page["next_cursor"]
    last_page = client.get(path, params=query | {"cursor": page["next_cursor"]}).json()
    assert [item["id"] for item in last_page["items"]] == [first.id]
    assert last_page["next_cursor"] is None
    for search, status, expected in [
        ("soát_100% / a+b", "backlog", [second.id, first.id]),
        ("_100", "backlog", [second.id, first.id]),
        ("100%", "backlog", [second.id, first.id]),
        (display_name, "failed", [failed.id]),
        (older.name, "backlog", [stale.id]),
        (first.title, "backlog", [first.id]),
        (first.id[:8], "backlog", [first.id]),
    ]:
        response = client.get(path, params=params | {"limit": 10, "search": search, "status": status})
        assert [item["id"] for item in response.json()["items"]] == expected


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
