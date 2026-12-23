import shutil

from conftest import dispatch, task

from agensh_factory.runner import Runner


def test_real_worker_checkout_is_not_a_mirror_worktree(client, project, settings, repository):
    root = "/api/projects/" + project["id"]
    attempt = dispatch(client, project, task(client, project)).json()
    runner = Runner(settings)
    try:
        runner.tick()
        for future in list(runner.futures):
            future.result(timeout=20)
    finally:
        runner.pool.shutdown()
        runner.engine.dispose()
    reply = client.get(root + "/git/worktrees")
    assert reply.status_code == 200
    assert str(settings.data) not in reply.text and str(repository) not in reply.text
    [checkout] = reply.json()["items"]
    assert checkout["id"] == attempt["id"] and checkout["task_id"] == attempt["task_id"]
    assert checkout["observation"]["state"] == "observed" and checkout["observation"]["seen_at"]
    assert checkout["observation"]["branch"] == "factory/" + attempt["id"]
    assert checkout["observation"]["sha"] == checkout["head_sha"]
    assert checkout["passed"] == checkout["total"] == 1
    graph = client.get(root + "/git").json()
    assert [tree["kind"] for tree in graph["mirror_worktrees"]] == ["bare"]
    branch = next(b for b in graph["branches"] if b["name"] == checkout["branch"])
    assert branch["attempt"]["id"] == checkout["id"] and not branch["attempt"]["stale"]
    from agensh_factory.worktrees import refresh

    folder = settings.data / "attempts" / attempt["id"] / "work"
    shutil.rmtree(folder)
    assert refresh(client.app.state.sessions, settings) == 1
    [missing] = client.get(root + "/git/worktrees").json()["items"]
    assert missing["observation"]["state"] == "missing"
    folder.symlink_to(repository)
    assert refresh(client.app.state.sessions, settings) == 1
    [unavailable] = client.get(root + "/git/worktrees").json()["items"]
    assert unavailable["observation"]["state"] == "unavailable"
    assert "sha" not in unavailable["observation"]


def test_worktrees_bind_cursor_to_run_and_hide_paths(client, project, repository):
    from agensh_factory.models import Attempt, Run, Task

    pid = project["id"]
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    root = f"/api/projects/{pid}/git/worktrees"
    with client.app.state.sessions.begin() as db:
        run = Run(project_id=pid, name="clone", runtime="checks", checks=[])
        item = Task(project_id=pid, title="Compile", criteria="Test")
        db.add_all([item, run])
        db.flush()
        for i in range(4):
            db.add(
                Attempt(
                    project_id=pid,
                    task_id=item.id,
                    run_id=run.id if i else None,
                    runtime="checks",
                    idempotency_key=str(i),
                    workspace="HIDE_PATH",
                    status="failed",
                )
            )
    result = client.get(root, params={"limit": 2, "run_id": run.id})
    assert result.status_code == 200 and "HIDE_PATH" not in result.text
    assert all(i["observation"]["state"] == "unavailable" for i in result.json()["items"])
    token = result.json()["next_cursor"]
    assert len(client.get(root, params={"cursor": token, "run_id": run.id}).json()["items"]) == 1
    assert client.get(root, params={"cursor": token}).status_code == 422
    assert client.get(root.replace(pid, other["id"]), params={"run_id": run.id}).status_code == 409
