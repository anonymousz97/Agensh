import subprocess

from test_runs import create_run

from agensh_factory.gitops import git


def test_readiness_uses_each_projects_committed_tree(client, repository, tmp_path):
    second = tmp_path / "second"
    subprocess.run(["git", "init", "-q", "-b", "main", str(second)], check=True)
    git(second, "config", "user.name", "Test")
    git(second, "config", "user.email", "test@localhost")

    checks = [["pytest", "test_a.py"], ["pytest", "test_b.py"]]

    def register(repo, name, tracked, other):
        (repo / "README.md").write_text(f"Project {name}\n")
        (repo / tracked).write_text("def test_example(): pass\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", f"Add {name} tests")
        sha = git(repo, "rev-parse", "HEAD").strip()
        response = client.post(
            "/api/projects", json={"name": name, "repository": str(repo), "checks": checks}
        )
        assert response.status_code == 201, response.text
        project = response.json()
        run = create_run(client, project, runtime="codex", model="primary")
        (repo / tracked).rename(repo / other)
        return project["id"], run["id"], sha

    a = register(repository, "Alpha", "test_a.py", "test_b.py")
    b = register(second, "Beta", "test_b.py", "test_a.py")

    for (project_id, run_id, sha), first, last in [(a, 1, 0), (b, 0, 1), (a, 1, 0)]:
        url = f"/api/projects/{project_id}/readiness"
        selected = {"run_id": run_id}
        saved = client.get(url, params=selected).raise_for_status().json()
        preview = client.post(url + "/preview", json=selected).raise_for_status().json()
        assert saved["git"]["mirror_sha"] == sha
        expected = [
            dict(position=1, present=first, missing=last, unverified=0),
            dict(position=2, present=last, missing=first, unverified=0),
        ]
        assert saved["check_paths"] == expected
        assert preview["check_paths"] == expected
