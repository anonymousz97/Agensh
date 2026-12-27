"""Pre-dispatch advice must not execute commands, fetch a remote, or expose private argv."""

import json

import pytest
from conftest import task
from test_auth import member
from test_runs import create_run

from agensh_factory.gitops import git, mirror_path
from agensh_factory.models import Attempt, Project

DASH = ["npm", "--prefix", "services/dashboard", "run", "test"]
CONTRACTS = ["uv", "run", "--directory", "libs/contracts", "python", "-m", "pytest", "tests"]
SYNTAX = ["python3", "-m", "compileall", "-q", "libs/contracts/src"]
FROZEN = ["git", "diff", "--exit-code", "c" * 40, "HEAD"]
DASHBOARD = "services/dashboard/src/payments.tsx"
BASELINE = ["pytest", "README.md", "./README.md"]


def root(project):
    return "/api/projects/" + project["id"]


def configure(client, project, *checks):
    client.put(root(project) + "/checks", json={"checks": list(checks)}).raise_for_status()


@pytest.mark.parametrize(
    ("checks", "paths", "warnings", "outside"),
    [
        ([SYNTAX], [DASHBOARD], ["syntax_only", "no_tests", "scope_mismatch"], 1),
        ([CONTRACTS, FROZEN], [DASHBOARD], ["frozen_tree", "scope_mismatch"], 1),
        ([DASH, CONTRACTS], [DASHBOARD, "libs/contracts/src/types.py"], [], 0),
        ([DASH], [DASHBOARD, "libs/contracts/src/types.py"], ["scope_partial"], 1),
        ([DASH], ["services/dashboard_backup/a.ts"], ["scope_mismatch"], 1),
        (
            [["python", "-m", "unittest", "discover", "-s", "manuals_audit/checks"]],
            ["main.py"],
            ["scope_mismatch"],
            1,
        ),
        ([["pytest", "tests"]], [DASHBOARD], ["scope_unknown"], None),
        ([["pytest"], DASH], ["other/domain.py"], ["scope_unknown"], None),
        ([["echo", "pytest"]], [], ["no_tests", "unknown_checks"], None),
        ([["git", "diff", "--exit-code", "abc3128..HEAD"]], [], ["no_tests", "frozen_tree"], None),
        ([["git", "diff", "--check", "HEAD^", "HEAD"], DASH], [DASHBOARD], [], 0),
        ([["go", "test", "./..."]], ["main.go"], ["scope_unknown"], None),
        ([["cargo", "test", "--workspace"]], ["src/main.rs"], ["scope_unknown"], None),
        ([["go", "test", "-list", "."]], [], ["no_tests", "unknown_checks"], None),
        ([["cargo", "test", "--no-run"]], [], ["no_tests", "unknown_checks"], None),
    ],
)
def test_advisory_scope_matches_modules_not_arbitrary_prefixes(checks, paths, warnings, outside):
    from agensh_factory.check_quality import assess

    result = assess(checks, paths)
    assert result["warnings"] == warnings
    assert result["outside"] == outside
    assert result["targets"] == len(paths)
    assert "paths" not in result


def test_dashboard_advice_is_scoped_to_task_run_and_permissions(client, project, tmp_path):
    marker = tmp_path / "not-run"
    secret = "unrelated-private-path"
    configure(client, project, SYNTAX, ["python3", "-c", f"open({str(marker)!r},'w')", secret])
    run = create_run(client, project, runtime="codex")
    configure(client, project, DASH)
    item = task(client, project, title="Sửa " + DASHBOARD, description="Chạm tệp " + DASHBOARD)
    admin = root(project)
    url = admin + "/readiness"
    params = dict(task_id=item["id"])
    current = client.get(url, params=params).raise_for_status().json()
    assert current["checks"]["warnings"] == [] and current["checks"]["targets"] == 1
    assert current["compared"]["run_id"] == run["id"]
    assert current["compared"]["checks_changed"] and current["compared"]["positions"] == [1, 2]
    assert not current["compared"]["setup_changed"]
    assert current["check_paths"] == [dict(position=1, present=0, missing=1, unverified=0)]
    params.update(run_id=run["id"])
    old = client.get(url, params=params).raise_for_status().json()
    assert old["checks"]["kinds"] == ["syntax", "unknown"]
    assert old["checks"]["outside"] == 1
    assert old["compared"]["run_id"] is None
    assert old["compared"]["checks_changed"]
    assert not marker.exists() and secret not in json.dumps(old)
    peer = member(client)
    assert peer.get(url).status_code == 403
    client.put(admin + "/members/alice", json={"role": "viewer"}).raise_for_status()
    info = peer.get(url, params=params).raise_for_status().json()
    assert info["checks"] == old["checks"]
    assert info["check_paths"] == old["check_paths"]
    assert secret not in json.dumps(info) and str(tmp_path) not in json.dumps(info)
    assert client.get(url, params={"run_id": "0" * 32}).status_code == 409
    assert client.get(url, params={"task_id": "0" * 32}).status_code == 409
    page = client.get(admin + "/tasks/page", params={"with_agent": True, "agent_run_id": run["id"]})
    assert "scope_mismatch" in page.json()["items"][0]["check_advice"]["warnings"]
    assert not marker.exists()


def test_project_and_run_observe_their_own_checks_at_the_same_mirror_sha(client, project):
    configure(client, project, ["pytest"], BASELINE, ["pytest", "."])
    run = create_run(client, project, runtime="codex")
    configure(client, project, CONTRACTS)
    url = root(project) + "/readiness"
    current = client.get(url).raise_for_status().json()
    saved = client.get(url, params={"run_id": run["id"]}).raise_for_status().json()
    assert current["git"]["mirror_sha"] == saved["git"]["mirror_sha"]
    assert current["check_paths"] == [dict(position=1, present=0, missing=1, unverified=0)]
    assert saved["check_paths"] == [
        dict(position=2, present=1, missing=0, unverified=0),
        dict(position=3, present=1, missing=0, unverified=0),
    ]

    preview = client.post(url + "/preview", json={"run_id": run["id"]}).raise_for_status().json()
    assert preview["check_paths"] == saved["check_paths"]
    assert client.post(url + "/preview", json={"run_id": run["id"], "checks": [CONTRACTS]}).status_code == 409
    assert client.post(url + "/preview", json={"run_id": "0" * 32}).status_code == 409


def test_preview_compares_unsaved_policy_without_executing_or_persisting(client, project, tmp_path):
    url = root(project) + "/readiness/preview"
    proposal = dict(checks=[CONTRACTS, FROZEN], goal="Update services/dashboard")
    old = client.get("/api/projects").json()
    preview = client.post(url, json=proposal).raise_for_status().json()
    assert preview["checks"]["warnings"] == ["frozen_tree", "scope_mismatch"]
    assert preview["check_paths"] == [dict(position=1, present=0, missing=1, unverified=0)]
    marker = tmp_path / "private-execution-marker"
    secret = "private-draft-marker.py"
    draft = [
        ["python3", "-c", f"open({str(marker)!r},'w')"],
        [*BASELINE, secret, "README.md::private-selector-marker"],
        ["pytest", "tests/*.py"],
    ]
    result = client.post(url, json={"checks": draft}).raise_for_status().json()
    assert result["check_paths"] == [dict(position=2, present=1, missing=1, unverified=1)]
    goal = f"Update services/dashboard/{secret}"
    with_goal = client.post(url, json={"checks": draft, "goal": goal}).raise_for_status().json()
    assert with_goal["check_paths"] == result["check_paths"]
    assert with_goal["checks"]["targets"] == 1 and result["checks"]["targets"] == 0
    assert secret not in json.dumps(with_goal) and str(marker) not in json.dumps(with_goal)
    assert "private-selector-marker" not in json.dumps(with_goal)
    assert not marker.exists()
    peer = member(client)
    client.put(root(project) + "/members/alice", json={"role": "operator"}).raise_for_status()
    assert peer.post(url, json=proposal).status_code == 403
    allowed = peer.post(url, json={"goal": "Update services/dashboard"}).raise_for_status().json()
    assert allowed["checks"]["targets"] == 1
    assert allowed["check_paths"] == []
    assert client.post(url, json={"checks": ["ls"]}).status_code == 422
    assert client.post(url, json={"goal": "a" * 6001}).status_code == 422
    assert client.get("/api/projects").json() == old


def test_local_tracking_is_observed_without_fetch_with_pending_sync(client, project, settings, repository):
    admin = root(project)
    git(repository, "remote", "add", "origin", "https://invalid.invalid/repo")
    git(repository, "config", "branch.main.remote", "origin")
    git(repository, "config", "branch.main.merge", "refs/heads/main")
    original = git(repository, "rev-parse", "HEAD")
    git(repository, "update-ref", "refs/remotes/origin/main", original)
    (repository / "code.py").write_text("x = 1\n")
    git(repository, "add", "code.py")
    git(repository, "commit", "-qm", "new source")
    head = git(repository, "rev-parse", "HEAD")
    payload = dict(base_sha=original, source_sha=head, idempotency_key="pending-sync")
    pending = client.post(admin + "/sync", json=payload).raise_for_status().json()
    assert not (repository / ".git/FETCH_HEAD").exists()
    result = client.get(admin + "/readiness").raise_for_status().json()
    graph = result["git"]
    assert graph["mirror_sha"] == graph["upstream_sha"] == original
    assert graph["source_sha"] == head and graph["mirror_source"]["behind"] == 1
    assert graph["source_upstream"]["ahead"] == 1
    assert graph["upstream_ref"] == "refs/remotes/origin/main"
    assert 0 < graph["upstream_updated_at"] <= result["observed_at"]
    assert graph["pending_sync"]["id"] == pending["id"]
    assert {"sync_pending", "source_newer"} <= set(graph["warnings"])
    assert not (repository / ".git/FETCH_HEAD").exists()
    with client.app.state.sessions() as db:
        assert git(mirror_path(settings, db.get(Project, project["id"])), "rev-parse", "main") == original
    assert "invalid.invalid" not in json.dumps(graph)
    preview = (
        client.post(admin + "/readiness/preview", json={"checks": [["pytest", "code.py"]]})
        .raise_for_status()
        .json()
    )
    assert preview["check_paths"] == [dict(position=1, present=0, missing=1, unverified=0)]


def test_previewed_base_is_a_guard_not_a_client_selected_checkout(client, project, settings):
    from test_plans import open_run, request

    admin = root(project)
    item = task(client, project)
    uri = admin + "/tasks/" + item["id"] + "/dispatch"
    run = open_run(client, project)
    prompt = request(run)
    base = client.get(admin + "/readiness").json()["git"]["mirror_sha"]
    payload = dict(
        version=item["version"], runtime="codex", run_id=run["id"], idempotency_key="expected-unmoved"
    )
    for path, body in ((uri, payload), (admin + "/plans", prompt)):
        assert client.post(path, json=dict(body, expected_base_sha="HEAD")).status_code == 422
        assert client.post(path, json=dict(body, expected_base_sha="0" * 40)).status_code == 409
        assert not client.get(admin + "/attempts").json()
    plan = client.post(admin + "/plans", json=dict(prompt, expected_base_sha=base)).raise_for_status().json()
    queued = client.post(uri, json=dict(payload, expected_base_sha=base)).raise_for_status().json()
    assert queued["base_sha"] == base
    assert client.post(uri, json=dict(payload, expected_base_sha=base)).json()["id"] == queued["id"]
    assert client.post(uri, json=dict(payload, expected_base_sha="0" * 40)).status_code == 409
    assert client.get(admin + "/attempts/" + plan["items"][0]["attempt_id"]).json()["base_sha"] == base
    assert not client.get(admin + "/readiness", params={"attempt_id": queued["id"]}).json()["scope_available"]
    with client.app.state.sessions.begin() as db:
        from agensh_factory.domain import Rejected
        from agensh_factory.gitops import workspace

        repo = db.get(Project, project["id"])
        mirror = mirror_path(settings, repo)
        next_tip = git(
            mirror,
            "commit-tree",
            git(mirror, "rev-parse", base + "^{tree}"),
            "-p",
            base,
            "-m",
            "Another approval",
        )
        git(mirror, "update-ref", "refs/heads/main", next_tip, base)
        with pytest.raises(Rejected, match="base changed"):
            workspace(settings, repo, db.get(Attempt, queued["id"]))
    assert client.post(uri, json=dict(payload, expected_base_sha=base)).json()["id"] == queued["id"]


def test_preview_of_actual_diff_uses_the_delivered_checks(client, project, settings):
    from test_plans import open_run
    from test_revision import candidate

    from agensh_factory.scheduler import Admission

    configure(client, project, CONTRACTS)
    item = task(client, project)
    admin = root(project)
    path = admin + "/tasks/" + item["id"] + "/dispatch"
    run = open_run(client, project)
    command = dict(
        version=item["version"], run_id=run["id"], runtime="codex", idempotency_key="scope-evidence"
    )
    aid = client.post(path, json=command).raise_for_status().json()["id"]
    with client.app.state.sessions.begin() as db:
        row = Admission(db, 2).next()
        candidate(db, settings, row, "x=1", "unrelated.py")
        db.get(Project, project["id"]).checks = [["pytest"]]
    info = client.get(admin + "/readiness", params={"attempt_id": aid}).raise_for_status().json()
    assert info["scope_available"] and info["mode"] == "changes"
    assert info["checks"]["warnings"] == ["scope_mismatch"]
    assert info["checks"]["outside"] == info["checks"]["targets"] == 1
    assert info["check_paths"] == [dict(position=1, present=0, missing=1, unverified=0)]


def test_attempt_path_observations_require_checks_recorded_for_its_head(client, project, settings):
    from test_plans import open_run
    from test_revision import candidate

    from agensh_factory.runner import Runner
    from agensh_factory.scheduler import Admission

    historical_path = "private-attempt-marker.py"
    configure(client, project, ["pytest", historical_path])
    item = task(client, project)
    run = open_run(client, project)
    admin = root(project)
    dispatch = f"{admin}/tasks/{item['id']}/dispatch"
    payload = dict(
        version=item["version"], run_id=run["id"], runtime="codex", idempotency_key="path-evidence"
    )
    aid = client.post(dispatch, json=payload).raise_for_status().json()["id"]
    with client.app.state.sessions.begin() as db:
        row = Admission(db, 2).next()
        head = candidate(db, settings, row, "x = 1\n", historical_path)
        row.checks = [
            dict(command=["pytest", "wrong-head.py"], head_sha=row.base_sha),
            dict(command=BASELINE),
            *row.checks,
        ]
        base = row.base_sha
        Runner.finish(None, db, row, "failed")
    url = admin + "/readiness"
    params = {"attempt_id": aid}
    recorded = client.get(url, params=params).raise_for_status().json()
    assert recorded["check_paths"] == [dict(position=3, present=1, missing=0, unverified=0)]

    configure(client, project, ["pytest", "current-policy.py"])
    with client.app.state.sessions.begin() as db:
        mirror = mirror_path(settings, db.get(Project, project["id"]))
        tip = git(
            mirror, "commit-tree", git(mirror, "rev-parse", base + "^{tree}"), "-p", head, "-m", "Advance"
        )
        git(mirror, "update-ref", "refs/heads/main", tip, base)

    current = client.get(url, params=params).raise_for_status().json()
    assert current["git"]["mirror_sha"] == tip
    assert current["scope_available"] and current["compared"] is None
    assert current["checks"] == recorded["checks"]
    assert current["check_paths"] == recorded["check_paths"]
    assert historical_path not in json.dumps(current)

    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, aid)
        row.head_sha = "0" * 40
        row.checks = [dict(command=["pytest", historical_path], head_sha=row.head_sha)]
    unreadable = client.get(url, params=params).raise_for_status().json()
    assert not unreadable["scope_available"]
    assert unreadable["check_paths"] == [dict(position=1, present=0, missing=0, unverified=1)]
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, aid)
        row.head_sha = head
        row.checks = []
    absent_evidence = client.get(url, params=params).raise_for_status().json()
    assert absent_evidence["scope_available"]
    assert absent_evidence["check_paths"] == []
