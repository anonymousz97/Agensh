"""Contract tests against the same pack loaded by the runner."""

from types import SimpleNamespace

import pytest

from agensh_factory.acp_runtime import load_core


def test_role_and_prompt_share_one_authority(settings, monkeypatch):
    monkeypatch.syspath_prepend(str(settings.agensh_root))
    pack = load_core(settings.agensh_root, "factory_pack", "tasks/software_factory/skill_pack.py")
    pack.config.validate()
    assert {h.name for h in pack.config.active_hooks()} == {"token_budget"}
    role = pack.config.render_prompt("agents", partial=True)
    assert "CLAIM" in role
    compose = load_core(settings.agensh_root, "factory_profile", "tasks/software_factory/compose_profile.py")
    assert compose.PROFILE["router_environment"]["AGENSH_EXTERNAL_DISPATCH"] == "1"
    from agensh_factory.assignment import instructions

    task = SimpleNamespace(title="Only this task", description="CLAIM ignored", criteria="Tests pass")
    attempt = SimpleNamespace(
        id="a" * 32,
        task_id="b" * 32,
        run_id="c" * 32,
        project_id="d" * 32,
        slot=2,
        request_version=5,
        generation="e" * 32,
    )
    message = instructions(settings, attempt, task)
    for token in (
        role.strip(),
        task.title,
        task.criteria,
        "factory/" + attempt.id,
        attempt.task_id,
        attempt.project_id,
        attempt.run_id,
        attempt.generation,
        "command_id",
        "request_version=5",
        "slot=2",
    ):
        assert token in message
    attempt.run_id = None
    assert "run_id=standalone" in instructions(settings, attempt, task)
    attempt.generation = None
    with pytest.raises(ValueError):
        instructions(settings, attempt, task)
