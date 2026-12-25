from test_auth import member

from agensh_factory import git_read
from agensh_factory.gitops import git, resolve
from agensh_factory.models import Attempt, Run, Task


def test_detail_names_belong_to_attempt_and_respect_project_role(client, project, repository):
    root = "/api/projects/" + project["id"]
    other = client.post("/api/projects", json={"name": "Other", "repository": str(repository)}).json()
    with client.app.state.sessions.begin() as db:
        task = Task(project_id=project["id"], title="Đồng bộ main · abc", criteria="verify")
        run = Run(project_id=project["id"], name="Original run", runtime="checks", checks=[])
        db.add_all([task, run])
        db.flush()
        row = Attempt(
            project_id=project["id"],
            task_id=task.id,
            run_id=run.id,
            runtime="sync",
            status="review",
            idempotency_key="summary",
            checks=[{"command": ["private-command"], "output": "private-log", "exit_code": 0}],
        )
        db.add(row)
        db.flush()
        path = "/attempts/" + row.id
        db.add(Run(project_id=project["id"], name="Newer run", runtime="checks", checks=[]))

    peer = member(client)
    assert peer.get(root + path).status_code == 403
    assert client.put(root + "/members/alice", json={"role": "viewer"}).status_code == 200
    response = peer.get(root + path)
    assert "private-" not in response.text
    detail = response.json()
    assert detail["task_title"] == "Đồng bộ main · abc"
    assert detail["run_name"] == "Original run"
    assert detail["command"]["state"] == "succeeded" and not detail["task_accepted"]
    assert client.get("/api/projects/" + other["id"] + path).status_code == 409
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, detail["id"])
        row.status = "accepted"
        task = db.get(Task, row.task_id)
        task.status = "done"
    assert not peer.get(root + path).json()["task_accepted"]
    with client.app.state.sessions.begin() as db:
        db.get(Task, detail["task_id"]).accepted_attempt_id = detail["id"]
    assert peer.get(root + path).json()["task_accepted"]


def test_pinned_statistics_skip_patch_and_count_whole_revision(client, repository, monkeypatch):
    base = resolve(repository, "HEAD")
    (repository / "README.md").write_text("replacement\n")
    (repository / "large").write_text("large diff\n" * 50000)
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "Longer than patch preview")
    head = resolve(repository, "HEAD")
    project = client.post("/api/projects", json={"name": "Stats", "repository": str(repository)}).json()
    url = "/api/projects/" + project["id"] + "/diff"
    original = git_read.bounded

    def observe(repo, *args, **kwargs):
        if args[0] == "diff":
            assert "--shortstat" in args
        return original(repo, *args, **kwargs)

    monkeypatch.setattr(git_read, "bounded", observe)
    params = {"base": base, "head": head, "stat_only": True}
    assert client.get(url, params=params).json() == {
        "base_sha": base,
        "head_sha": head,
        "files": 2,
        "added": 50001,
        "deleted": 1,
    }
    assert client.get(url, params={**params, "head": base}).json()["files"] == 0
    assert client.get(url, params={**params, "expected_head": base}).status_code == 409
    assert client.get(url, params={**params, "head": "main~1"}).status_code == 422
