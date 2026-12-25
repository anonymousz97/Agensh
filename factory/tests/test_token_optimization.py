"""Profile changes must reach both native transports, but never change an existing grant."""

import os
from dataclasses import replace

import pytest
from conftest import task
from sqlalchemy import select
from test_agents import configure
from test_budget_admission import ready_queue
from test_runs import create_run, dispatch_run, drain

from agensh_factory import assignment
from agensh_factory.acp_runtime import adapter
from agensh_factory.models import Attempt, Event, Run, Task, Usage
from agensh_factory.runner import Runner


def test_read_policy_pinned_per_field_and_applied_to_both_commands(client, project, settings, monkeypatch):
    monkeypatch.setenv("HARNESS_VERSION", "0.180.0")
    default = {
        "targeted_reads": True,
        "compact_tools": True,
        "tool_output_token_limit": 2000,
        "baseline_checks": True,
        "detect_repeated_actions": True,
        "no_progress_warning": True,
    }
    assert configure(client, profiles={"default": default}).is_success
    roles = {
        "main": {"baseline_checks": False, "tool_output_token_limit": 3000},
        "helper": {"compact_tools": False, "targeted_reads": False, "tool_output_token_limit": 0},
    }
    assert configure(client, project, profiles=roles).is_success
    run = create_run(client, project, runtime="agensh")
    item = task(client, project, agent={"role": "main"})
    path = f"/api/projects/{project['id']}/tasks/{item['id']}/agent?run_id={run['id']}"
    preview = client.get(path).json()["agent_profile"]
    assert preview["targeted_reads"] and preview["tool_output_token_limit"] == 3000
    assert not preview["baseline_checks"] and preview["detect_repeated_actions"]
    first = dispatch_run(client, project, run, item).json()
    second = (
        dispatch_run(client, project, run, task(client, project, agent={"role": "helper"}))
        .raise_for_status()
        .json()
    )
    assert configure(client, project, 1, profiles={}).is_success
    with client.app.state.sessions.begin() as db:
        scope = db.get(Run, run["id"])
        for data, limit in [(first, 3000), (second, 0)]:
            row = db.get(Attempt, data["id"])
            row.generation, row.slot = "a" * 32, 1
            active = scope if row.run_id else None
            prompt = assignment.instructions(settings, row, db.get(Task, row.task_id))
            args = assignment.direct_command(settings, active, row, prompt)
            options = assignment.options(row, active)
            acp = adapter(settings.agensh_root, {**options, "codex_binary": "codex"})
            cfg = acp.session_options("/work")
            cmd = acp.process_command()
            assert cmd[:4] == ["codex", "app-server", "--disable", "multi_agent"]
            assert "--strict-config" in cmd and "--no-subagents" in args
            assert cfg["approvalPolicy"] == "never" and cfg["sandbox"] == "workspace-write"
            assert "--ignore-user-config" in args and args[-2:] == ["--", prompt]
            assert "Do not push" in prompt and "AGENTS.md" in prompt
            if limit:
                assert "unchanged" in prompt and "3000" in prompt
                for cli in (cmd, args):
                    for feature in ("apps", "plugins"):
                        assert cli[cli.index(feature) - 1] == "--disable"
                assert args[args.index("--web-search") + 1] == "disabled"
                assert cmd[cmd.index("-c") + 1] == 'web_search="disabled"'
                assert args[args.index("-c") + 1] == "tool_output_token_limit=3000"
                assert cfg["config"] == {"tool_output_token_limit": 3000}
            else:
                assert "unchanged" not in prompt
                assert "plugins" not in args + cmd and "apps" not in args + cmd
                assert "--web-search" not in args and "-c" not in cmd
                assert "-c" not in args and "config" not in cfg
            row.slot = None
    assert client.get(path).json()["agent_profile"]["tool_output_token_limit"] == 2000


def test_limits_are_strict_and_cannot_become_arbitrary_codex_config(client, project):
    for field, value in [
        ("tool_output_token_limit", -1),
        ("tool_output_token_limit", 511),
        ("tool_output_token_limit", 100001),
        ("tool_output_token_limit", True),
        ("tool_output_token_limit", "5 --sandbox danger-full-access"),
        ("targeted_reads", 1),
        ("compact_tools", "true"),
        ("baseline_checks", "true"),
        ("config", {"sandbox_mode": "invalid"}),
    ]:
        assert configure(client, project, profiles={"main": {field: value}}).status_code == 422
    assert configure(client, project, profiles={"default": {"tool_output_token_limit": 512}}).is_success


@pytest.mark.parametrize(
    "command",
    [
        "import sys; sys.exit(7)",
        "from pathlib import Path; Path('misplaced').write_text('not a clean check')",
    ],
)
def test_failed_baseline_blocks_dispatch_and_does_not_debit_usage(client, project, settings, command):
    assert configure(client, project, profiles={"default": {"baseline_checks": True}}).is_success
    run = ready_queue(client, project)
    with client.app.state.sessions.begin() as db:
        db.get(Run, run["id"]).checks = [["python3", "-c", command]]
    attempt = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    # An absent harness guards this failure-path test against accidental provider calls.
    worker = Runner(replace(settings, codex_binary=str(settings.data / "absent")))
    try:
        worker.tick(controls=False)
        drain(worker)
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()
    with client.app.state.sessions() as db:
        row = db.get(Attempt, attempt["id"])
        assert row.status == "failed" and row.error.startswith("baseline:")
        assert not row.native_session and not row.head_sha and not row.checks
        assert not row.telemetry_error and not db.scalar(select(Usage.id))
        ev = db.scalars(select(Event).where(Event.kind == "optimization.baseline")).one()
        assert ev.detail["status"] == "failed" and ev.detail["base_sha"] == row.base_sha
        assert not (settings.data / "attempts" / row.id / "work" / "misplaced").exists()


def test_focus_can_batch_reads_without_setting_a_hard_cap(client, project, settings):
    assert configure(client, project, profiles={"default": {"targeted_reads": True}}).is_success
    run = create_run(client, project, runtime="codex")
    item = task(client, project)
    queued = dispatch_run(client, project, run, item).raise_for_status().json()
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        row.generation, row.slot = "f" * 32, 1
        prompt = assignment.instructions(settings, row, db.get(Task, row.task_id))
        args = assignment.direct_command(settings, db.get(Run, run["id"]), row, prompt)
        assert "batch" in prompt.lower() and "2000 tokens" not in prompt and "-c" not in args
        assert "checks" in prompt and "AGENTS.md" in prompt


def test_starting_points_are_pinned_bounded_and_exclude_contents(client, project, repository, settings):
    from agensh_factory.gitops import git

    folder = repository / "src"
    folder.mkdir()
    (folder / "AGENTS.md").write_text("PRIVATE_POLICY")
    (folder / "parser.py").write_text(
        "\n# hidden\n\nasync def parse(value='sensitive'):\n    return value\n\ndef unmentioned(): pass\ndef __init__(): pass\n"
    )
    (folder / "script.ts").write_text("export function processInput() { /* private */ }")
    (folder / "oversize.py").write_text("def oversized(): pass\n" + "#" * 300000)
    (folder / "link.py").symlink_to(folder / "parser.py")
    (repository / "__init__.py").write_text("# package")
    (repository / ".hidden.py").write_text("def hidden(): pass")
    git(repository, "add", "-A")
    git(repository, "commit", "-qm", "Add source")
    base = git(repository, "rev-parse", "HEAD")
    (folder / "parser.py").write_text("def parse(): pass")
    (folder / "untracked.py").write_text("def parse(): pass")
    assert configure(client, project, profiles={"default": {"targeted_reads": True}}).is_success
    run = create_run(client, project, runtime="codex")
    item = task(
        client,
        project,
        description=(
            "Review parse in src/parser.py. Check processInput in src/script.ts. Exclude src/link.py, ../src/parser.py, "
            ".hidden.py hidden, src/oversize.py oversized, src/untracked.py, src/missing.py. No __init__.py edits."
        ),
    )
    queued = dispatch_run(client, project, run, item).raise_for_status().json()
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        row.generation, row.slot = "d" * 32, 1
        work = db.get(Task, row.task_id)
        plain = assignment.instructions(settings, row, work)
        prompt = assignment.instructions(settings, row, work, checkout=repository, base=base)
        anchors = prompt.removeprefix(plain)
        assert anchors and len(anchors) < 1500
        assert "src/parser.py" in anchors and "parse:4" in anchors and "processInput:1" in anchors
        assert "src/AGENTS.md" in anchors
        for absent in [
            "unmentioned",
            "__init__:",
            "__init__.py",
            "PRIVATE_POLICY",
            "sensitive",
            "link.py",
            "oversize.py",
            "untracked.py",
            ".hidden",
            "../",
            "missing.py",
        ]:
            assert absent not in anchors
        row.agent_profile = {**row.agent_profile, "targeted_reads": False}
        assert assignment.instructions(
            settings, row, work, checkout=repository, base=base
        ) == assignment.instructions(settings, row, work)


@pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="requires offline CI image")
def test_pr_baseline_uses_isolated_ci_before_native_session(client, project, settings):
    from agensh_factory.preflight import docker_host

    assert configure(client, project, profiles={"main": {"baseline_checks": True}}).is_success
    run = ready_queue(client, project, delivery="gitea")
    image = docker_host()
    with client.app.state.sessions.begin() as db:
        r = db.get(Run, run["id"])
        r.preflight = {"docker": image}
        r.checks = [
            [
                "python3",
                "-c",
                (
                    "import os,pathlib,sys; "
                    "isolated = os.getuid()==65534 and os.getcwd()=='/work' and not pathlib.Path('.git').exists(); "
                    "sys.exit(37 if isolated else 49)"
                ),
            ]
        ]
    attempt = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    worker = Runner(replace(settings, codex_binary=str(settings.data / "absent")))
    try:
        worker.tick(controls=False)
        drain(worker)
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()
    with client.app.state.sessions() as db:
        row = db.get(Attempt, attempt["id"])
        assert row.status == "failed" and row.error.startswith("baseline:")
        assert "exit 37" in row.error
        assert not row.native_session and not row.head_sha and not db.scalar(select(Usage.id))


def test_hints_do_not_report_partial_or_misleading_paths(settings):
    from agensh_factory.acp_runtime import load_core

    policy = load_core(settings.agensh_root, "factory_assignment", "tasks/software_factory/assignment.py")
    files = [str(i) + "p" * 150 + ".py · " + "a" * 62 + ":29" for i in range(6)]
    docs = [str(i) + "d" * 143 + "/AGENTS.md" for i in range(6)]
    result = policy.render_hints(files, docs)
    assert files[0] in result and docs[0] in result and len(result) <= 1500
    for entry in files + docs:
        assert entry[:8] not in result or entry in result
    assert policy.render_hints([], docs) == ""


def test_source_hints_normalize_explicit_relative_paths_without_following_symlink_rules(repository):
    from types import SimpleNamespace

    from agensh_factory.gitops import git
    from agensh_factory.source_hints import hints

    source = repository / "service"
    source.mkdir()
    (source / "main.py").write_text("def build(): pass")
    (source / "AGENTS.md").symlink_to("../outside-instructions")
    (repository / "private.py").write_text("def hidden(): pass")
    git(repository, "add", "-A")
    git(repository, "commit", "-qm", "Add relative sources")
    sha = git(repository, "rev-parse", "HEAD")
    item = SimpleNamespace(
        title="Check build",
        description="Read ./service/main.py:1 and avoid /private.py, ../private.py",
        criteria="Keep hidden isolated",
    )
    files, rules = hints(repository, sha, item)
    assert files == ["service/main.py · build:1"]
    assert "service/AGENTS.md" not in rules
