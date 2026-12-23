import subprocess

from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Project


def branch_graph(repo):
    start = resolve(repo, "main")
    git(repo, "checkout", "-qb", "feature")
    (repo / "patch.txt").write_text("from feature")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Patch")
    feature = resolve(repo, "HEAD")
    git(repo, "checkout", "main")
    git(repo, "commit", "--allow-empty", "-qm", "Independent change")
    git(repo, "merge", "--no-ff", "-qm", "Merge feature", "feature")
    return start, feature, resolve(repo, "HEAD")


def register(client, repo):
    reply = client.post(
        "/api/projects", json={"name": "DAG", "repository": str(repo), "checks": [["python3", "-V"]]}
    )
    assert reply.status_code == 201
    return "/api/projects/" + reply.json()["id"]


def mirror(client, root):
    with client.app.state.sessions() as db:
        return mirror_path(client.app.state.settings, db.get(Project, root.split("/")[-1]))


def test_inventory_cursors_topology_and_redacted_mirror_paths(client, repository):
    start, feature, merged = branch_graph(repository)
    # Include a tag of the same name and >200 distinct branch names.
    git(repository, "tag", "feature", start)
    subprocess.run(
        ["git", "-C", str(repository), "update-ref", "--stdin"],
        input="".join(f"create refs/heads/topic/{n:03d} {start}\n" for n in range(205)),
        text=True,
        check=True,
    )
    root = register(client, repository)
    first = client.get(root + "/git?limit=2")
    assert first.status_code == 200
    data = first.json()
    assert data["branch_count"] == 207 and data["base_sha"] == merged
    assert len(data["branches"]) == len(data["commits"]) == 2
    assert data["branches"][0]["name"] == "feature"
    assert data["branches"][0]["sha"] == feature
    assert (data["branches"][0]["ahead"], data["branches"][0]["behind"]) == (0, 2)
    assert data["commits"][0]["sha"] == merged and feature in data["commits"][0]["parents"]
    assert data["mirror_worktrees"] == [{"kind": "bare", "branch": None, "sha": None}]
    assert str(repository.parent) not in first.text
    more = client.get(root + "/git", params={"commit_cursor": data["next_commit_cursor"], "limit": 4}).json()
    all_commits = data["commits"] + more["commits"]
    assert len({c["sha"] for c in all_commits}) == len(all_commits) == 4
    assert all_commits[-1]["sha"] == start and more["next_commit_cursor"] is None
    current = data
    names = [b["name"] for b in data["branches"]]
    while cursor := current["next_branch_cursor"]:
        current = client.get(root + "/git", params={"limit": 50, "branch_cursor": cursor}).json()
        names.extend(b["name"] for b in current["branches"])
    assert len(set(names)) == len(names) == 207
    result = client.get(root + "/git", params={"search": "topic/204"}).json()
    assert [b["name"] for b in result["branches"]] == ["topic/204"]
    other = register(client, repository)
    for path, params in [
        (other, {"commit_cursor": data["next_commit_cursor"]}),
        (root, {"branch_cursor": data["next_commit_cursor"]}),
        (root, {"commit_cursor": "broken"}),
        (root, {"branch_cursor": data["next_branch_cursor"], "search": "topic"}),
        (root, {"limit": 101}),
    ]:
        assert client.get(path + "/git", params=params).status_code == 422
    git(mirror(client, root), "branch", "new-branch", start)
    assert client.get(root + "/git", params={"branch_cursor": data["next_branch_cursor"]}).status_code == 409


def test_diff_pins_only_literal_refs_or_full_shas_and_bounds_output(client, repository):
    start, feature, merged = branch_graph(repository)
    (repository / "large").write_text("password=REDACT_THIS\n" + "safe\n" * 50000)
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "Big patch")
    root = register(client, repository)
    url = root + "/diff"
    data = client.get(
        url, params={"base": start, "head": "main", "expected_head": resolve(repository, "HEAD")}
    ).json()
    assert data["truncated"] and len(data["patch"]) <= 150000 and "REDACT_THIS" not in data["patch"]
    repo = mirror(client, root)
    git(repo, "update-ref", "refs/heads/feature", merged)
    assert (
        client.get(url, params={"base": start, "head": "feature", "expected_head": feature}).status_code
        == 409
    )
    pinned = client.get(url, params={"base": start, "head": feature}).json()
    assert pinned["head_sha"] == feature and "from feature" in pinned["patch"]
    for ref in ("--bad", "HEAD~1", "main@{0}", ":/Patch", "main:README.md", "..", "feature^", feature[:8]):
        assert client.get(url, params={"base": start, "head": ref}).status_code == 422
