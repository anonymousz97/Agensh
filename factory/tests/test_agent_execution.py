"""Verify the real assignment boundary without starting a paid turn in the normal suite."""

import pytest
from conftest import task
from test_agents import configure
from test_budget_admission import ready_queue
from test_runs import create_run, dispatch_run

from agensh_factory import assignment
from agensh_factory.acp_runtime import adapter
from agensh_factory.budget import interrupt_if_exhausted
from agensh_factory.models import Attempt, Run, Task
from agensh_factory.scheduler import Admission
from agensh_factory.telemetry import record


def test_role_limit_does_not_hide_other_agents_and_debits_are_scoped(client, project):
    profile = {"max_concurrency": 1, "token_limit": 100}
    assert configure(client, project, profiles={"helper": profile}).is_success
    run = ready_queue(client, project)
    jobs = [
        dispatch_run(client, project, run, task(client, project, agent={"role": role})).json()["id"]
        for role in ("helper", "helper", "main")
    ]
    with client.app.state.sessions.begin() as db:
        first = Admission(db, 2).next()
        assert first.id == jobs[0]
        second = db.get(Attempt, jobs[1])
        admission = Admission(db, 2)
        assert admission.reason(second) == "role_capacity"
        main = admission.next()
        assert main.id == jobs[2]
        scope = db.get(Run, run["id"])
        for key, owner, amount in [("other", main, 200), ("cached", first, 80)]:
            record(
                db,
                project["id"],
                key,
                {
                    "usage": {
                        "input_tokens": amount,
                        "output_tokens": 10,
                        "cached_input_tokens": 60,
                        "reasoning_tokens": 4,
                    }
                },
                owner.id,
            )
        interrupt_if_exhausted(db, first, scope)
        assert not first.cancel_requested
        record(db, project["id"], "limit", {"usage": {"input_tokens": 6, "output_tokens": 4}}, first.id)
        interrupt_if_exhausted(db, first, scope)
        assert first.cancel_requested and not main.cancel_requested


def test_sandbox_prompt_and_options_follow_assignment(client, project, settings, monkeypatch):
    monkeypatch.setenv("HARNESS_VERSION", "0.180.0")
    profile = {
        "effort": "low",
        "timeout": 15,
        "skills": ["review", "test"],
        "permissions": "read-only",
        "instructions": "Summarize the risks",
    }
    assert configure(client, profiles={"reviewer": profile}).is_success
    item = task(client, project, agent={"role": "reviewer", "model": "task-model"})
    pr = create_run(client, project, runtime="agensh", delivery="gitea")
    assert dispatch_run(client, project, pr, item).status_code == 409
    run = create_run(client, project, runtime="codex", model="run-model", timeout=30)
    queued = dispatch_run(client, project, run, item).json()
    with client.app.state.sessions.begin() as db:
        row = db.get(Attempt, queued["id"])
        row.generation, row.slot = "b" * 32, 1
        scope = db.get(Run, run["id"])
        prompt = assignment.instructions(settings, row, db.get(Task, item["id"]))
        assert "Summarize the risks" in prompt and "reviewer" in prompt
        assert "read-only" in prompt and "regression" in prompt and "Do not push" in prompt
        args = assignment.direct_command(settings, scope, row, prompt)
        assert args[args.index("--model") + 1] == "task-model"
        assert args[args.index("--effort") + 1] == "low"
        assert args[args.index("--sandbox") + 1] == "read-only"
        assert "--no-subagents" in args and args[-2:] == ["--", prompt]
        config = assignment.options(row, scope)
        assert config["timeout"] == 15
        instance = adapter(settings.agensh_root, config)
        assert instance.session_options("/work")["sandbox"] == "read-only"
        assert instance.session_options("/work")["model"] == "task-model"
        assert instance.turn_options({"effort": "high", "threadId": "x"}) == {
            "effort": "low",
            "threadId": "x",
        }
        row.agent_profile = None
        legacy = assignment.options(row, scope)
        assert legacy["model"] == "run-model" and legacy["timeout"] == 30


def test_read_only_delivery_rejects_dirty_checkout_or_new_head(repository):
    from agensh_factory.gitops import git, resolve

    original = resolve(repository, "HEAD")
    assignment.verify_read_only(repository, original)
    (repository / "created").write_text("unauthorized change")
    with pytest.raises(ValueError, match="read-only"):
        assignment.verify_read_only(repository, original)
    git(repository, "add", "created")
    git(repository, "commit", "-m", "Changed HEAD")
    with pytest.raises(ValueError, match="read-only"):
        assignment.verify_read_only(repository, original)
