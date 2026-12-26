"""The control plane chooses an advertised profile. Only the worker resolves it to a HOME."""

import json
import time
from dataclasses import replace

import pytest
from conftest import dispatch, task
from test_runs import create_run, dispatch_run

from agensh_factory import antigravity as agy
from agensh_factory.domain import Rejected, control
from agensh_factory.models import WorkerSnapshot
from agensh_factory.runner import Runner


def test_profile_selection_does_not_modify_home_or_use_inherited_credentials(tmp_path, monkeypatch):
    root = tmp_path / "profiles"
    home = root / "team.1"
    home.mkdir(parents=True)
    (root / "link").symlink_to(home)
    monkeypatch.setenv("MULTIGRAVITY_PROFILES_DIR", str(root))
    monkeypatch.setenv("GEMINI_API_KEY", "wrong-account")
    monkeypatch.setenv("FACTORY_DATABASE_URL", "private")
    monkeypatch.setenv("GIT_DIR", "other")
    env = agy.environment("team.1")
    assert env["HOME"] == env["USERPROFILE"] == str(home.resolve())
    assert not {"GEMINI_API_KEY", "FACTORY_DATABASE_URL", "GIT_DIR"} & env.keys()
    assert not list(home.iterdir())
    for invalid in ("--help", "list", "rm", "../team.1", "link", "missing", "", "."):
        with pytest.raises(Rejected):
            agy.environment(invalid)


def test_worker_catalog_skips_unsafe_entries_and_degrades_per_profile(settings, monkeypatch, tmp_path):
    root = tmp_path / "profiles"
    for name in ("work", "second", "rm"):
        (root / name).mkdir(parents=True)
    monkeypatch.setenv("MULTIGRAVITY_PROFILES_DIR", str(root))
    monkeypatch.setattr(agy.shutil, "which", lambda value: "/bin/" + value)
    calls = []

    def probe(binary, arg, env):
        calls.append((binary, arg, env["HOME"]))
        if arg == "--help":
            return "--no-server --mode --sandbox --disable-slash-commands --input-format --output-format stream-json --settings --model"
        if arg == "--version":
            return "1.6.4"
        if arg == "list":
            return "Available profiles:\nwork\nsecond\nrm\nwork\n../x\nPRIVATE@example.com"
        if env["HOME"] == str(root / "second"):
            return ""
        if arg == "models":
            return "gemini-low\tGemini (Low)\n--help\tOption\nno tabs\nsecret@example.org"
        if arg == "usage":
            return (
                "Gemini Models\tWeekly Limit Remaining\t99%\t2027-01-02T11:24:00Z\n"
                "Claude and GPT models\tFive Hour Limit Remaining\t0%\t\n"
                "secret@example.org\tOther\t15%\t\nbad\tquota\t150%\t"
            )
        raise AssertionError(arg)

    monkeypatch.setattr(agy, "query", probe)
    result = agy.discover(replace(settings, agy_binary="agy"))
    assert result["version"] == "1.6.4"
    profiles = {item["name"]: item for item in result["profiles"]}
    assert set(profiles) == {"work", "second"}
    assert profiles["work"]["models"] == [{"id": "gemini-low", "name": "Gemini (Low)"}]
    assert [q["remaining"] for q in profiles["work"]["quotas"]] == [99, 0]
    assert not profiles["second"]["models"]
    assert all(arg in ("list", "--version", "--help", "models", "usage") for _, arg, _ in calls)
    assert "@" not in json.dumps(result) and str(root) not in json.dumps(result)


@pytest.fixture
def agy_worker(settings):
    runner = Runner(settings)
    with runner.sessions.begin() as db:
        control(db).runner_heartbeat = time.time()
        profiles = [
            {"name": name, "models": [{"id": model, "name": "Gemini"}], "quotas": []}
            for name, model in (("work", "gemini-low"), ("second", "gemini-high"))
        ]
        db.add(
            WorkerSnapshot(id=4, observed_at=time.time(), samples={"version": "1.6.4", "profiles": profiles})
        )
    try:
        yield runner
    finally:
        runner.pool.shutdown()
        runner.engine.dispose()


def test_immutable_run_routes_to_specific_account_without_codex(client, project, agy_worker):
    url = f"/api/projects/{project['id']}"
    catalog = client.get(url + "/agents").json()["antigravity"]
    assert catalog["status"] == "ready" and len(catalog["profiles"]) == 2
    run = create_run(client, project, runtime="antigravity", mgy_profile="work", model="gemini-low")
    assert run["harness"] == "antigravity" and run["mgy_profile"] == "work"
    item = task(client, project)
    assert dispatch(client, project, item, runtime="antigravity").status_code == 409
    response = dispatch_run(client, project, run, item)
    assert response.status_code == 202, response.text
    profile = response.json()["agent_profile"]
    assert profile["provider"] == profile["runtime"] == "antigravity"
    assert profile["model"] == "gemini-low" and profile["effort"] is None
    assert profile["mgy_profile"] == "work" and not profile["fallback_model"]
    assert dispatch_run(client, project, run, item).json()["id"] == response.json()["id"]


def test_no_silent_account_or_provider_fallback(client, project, agy_worker):
    url = f"/api/projects/{project['id']}/runs"
    request = dict(name="Pinned", runtime="antigravity", mgy_profile="work", model="gemini-low")
    for invalid in (
        {"runtime": "agensh"},
        {"mgy_profile": "../work"},
        {"mgy_profile": None},
        {"model": None},
        {"mgy_profile": "second"},
        {"effort": "high"},
        {"harness": "codex"},
    ):
        assert client.post(url, json={**request, **invalid}).status_code in (409, 422)
    with agy_worker.sessions.begin() as db:
        db.get(WorkerSnapshot, 4).observed_at -= 600
    assert client.post(url, json=request).status_code == 409


def test_only_admin_can_list_and_bind_profiles(client, project, agy_worker):
    from test_auth import member

    peer = member(client)
    base = f"/api/projects/{project['id']}"
    run = create_run(client, project, runtime="antigravity", mgy_profile="work", model="gemini-low")
    data = {"name": "Other", "runtime": "antigravity", "model": "gemini-high", "mgy_profile": "second"}
    item = task(client, project)
    for role in ("viewer", "operator", "owner"):
        client.put(base + "/members/alice", json={"role": role}).raise_for_status()
        assert peer.get(base + "/agents").raise_for_status().json()["antigravity"] is None
        assert peer.post(base + "/runs", json=data).status_code == 403
        for path in (
            "/runs",
            "/runs/page",
            "/runs/" + run["id"],
            "/tasks/page?with_agent=true&agent_run_id=" + run["id"],
        ):
            response = peer.get(base + path).raise_for_status()
            assert "mgy_profile" not in response.text
        if role == "operator":
            attempt = dispatch_run(peer, project, run, item).raise_for_status().json()
            assert attempt["runtime"] == "antigravity" and "mgy_profile" not in str(attempt)
        if role != "viewer":
            assert "mgy_profile" not in peer.get(base + "/attempts/page").raise_for_status().text
            assert "mgy_profile" not in peer.get(base + "/attempts/" + attempt["id"]).raise_for_status().text
            preview = base + "/tasks/" + item["id"] + "/agent?run_id=" + run["id"]
            assert "mgy_profile" not in peer.get(preview).raise_for_status().text
            assert client.get(preview).raise_for_status().json()["agent_profile"]["mgy_profile"] == "work"


def test_codex_policy_does_not_leak_into_antigravity_or_override_model_lock(client, project, agy_worker):
    from test_agents import configure

    defaults = dict(
        model="codex-only",
        effort="high",
        compact_tools=True,
        tool_output_token_limit=1000,
        token_limit=50000,
        permissions="read-only",
        fallback_model="other",
        skills=["review"],
    )
    configure(client, project, profiles={"main": defaults}).raise_for_status()
    run = create_run(client, project, runtime="antigravity", mgy_profile="work", model="gemini-low")
    row = dispatch_run(client, project, run, task(client, project)).raise_for_status().json()
    spec = row["agent_profile"]
    assert spec["model"] == "gemini-low" and spec["effort"] is None
    assert not spec["compact_tools"] and not spec["tool_output_token_limit"] and not spec["fallback_model"]
    assert (
        spec["token_limit"] == 50000 and spec["permissions"] == "read-only" and spec["skills"] == ["review"]
    )
    override = task(client, project, agent={"model": "codex-only"})
    assert dispatch_run(client, project, run, override).status_code == 409
    configure(client, disabled_models=["gemini-low"]).raise_for_status()
    assert dispatch_run(client, project, run, task(client, project)).status_code == 409


def test_unavailable_native_binary_fails_preflight_without_calling_codex(client, project, agy_worker):
    from test_runs import action, latest

    run = create_run(client, project, runtime="antigravity", mgy_profile="work", model="gemini-low")
    action(client, project, run, "start").raise_for_status()
    agy_worker.tick()
    state = latest(client, project, run)
    assert state["state"] == "failed" and "agy" in state["reason"]


def test_invocation_uses_single_stdin_prompt_without_mutating_shared_profile(settings, monkeypatch, tmp_path):
    from types import SimpleNamespace

    root = tmp_path / "profiles"
    (root / "team_one").mkdir(parents=True)
    monkeypatch.setenv("MULTIGRAVITY_PROFILES_DIR", str(root))
    monkeypatch.setattr(agy.shutil, "which", lambda value: "/bin/" + value)
    monkeypatch.setattr(agy, "preflight", lambda *_: ("/bin/agy", agy.environment("team_one"), "agy 1.6.4"))
    run = SimpleNamespace(
        id="run",
        runtime="antigravity",
        harness="antigravity",
        mgy_profile="team_one",
        model="gemini-low",
        preflight={"harness_version": "agy 1.6.4"},
    )
    row = SimpleNamespace(
        run_id="run",
        agent_profile={
            "provider": run.runtime,
            "model": run.model,
            "mgy_profile": "team_one",
            "permissions": "read-only",
        },
    )
    prompt = 'Private task\n{"event":"user"}'
    with agy.invocation(replace(settings, agy_binary="agy"), run, row, prompt) as (argv, env, stream):
        assert env["HOME"] == str(root / "team_one")
        assert all(
            arg not in argv for arg in (prompt, "team_one", "--dangerously-skip-permissions", "--continue")
        )
        assert "--no-server" in argv and "--sandbox" in argv
        assert "write_file(*)" in argv[argv.index("--settings") + 1]
        [turn] = stream.readlines()
        assert json.loads(turn)["message"]["content"] == prompt
    run.mgy_profile = "team_two"
    with pytest.raises(Rejected, match="assignment"), agy.invocation(settings, run, row, prompt):
        pass
    run.mgy_profile = "team_one"
    run.preflight["harness_version"] = "agy 1.6.3"
    with pytest.raises(Rejected), agy.invocation(settings, run, row, prompt):
        pass


def test_preflight_rejects_shared_server_or_missing_sandbox_before_loading_models(settings, monkeypatch):
    from types import SimpleNamespace

    standalone = replace(settings, agy_binary="agy", mgy_binary="")
    monkeypatch.setattr(agy.shutil, "which", lambda binary: "/bin/" + binary)
    run = SimpleNamespace(mgy_profile="@default", model="gemini-low")
    replies = {"--version": "1.6.4", "--help": "--input-format stream-json --output-format stream-json"}

    def read(binary, arg, env):
        assert arg in replies, "Do not query a profile on an incompatible CLI"
        return replies[arg]

    monkeypatch.setattr(agy, "query", read)
    with pytest.raises(Rejected, match="Antigravity"):
        agy.preflight(standalone, run)
    assert not agy.discover(standalone)["profiles"]
    run.mgy_profile = "vanished"
    with pytest.raises(Rejected, match="profile"):
        agy.preflight(standalone, run)
