"""CI preflight and cleanup must agree on one daemon, including after restart."""

from types import SimpleNamespace

import pytest

from agensh_factory import preflight
from agensh_factory.domain import Rejected


def simulate(monkeypatch):
    control = "a" * 32
    service = "b" * 32
    socket = "unix:///var/run/private-ci/docker.sock"
    calls = []

    def answer(args, error):
        calls.append(args)
        isolated = "--host" in args and socket in args
        if "info" in args:
            if args[-1] == "{{.ID}}":
                return service if isolated else control
            return "2 4294967296 29.5.3"
        if "compose" in args:
            return "5.1.0"
        if "inspect" in args:
            assert (preflight.CI_IMAGE in args) == isolated
            return "sha256:" + ("c" if isolated else "d") * 64
        raise AssertionError(error)

    monkeypatch.setenv("FACTORY_CI_DOCKER_HOST", socket)
    monkeypatch.setattr(preflight, "output", answer)
    return calls, socket


def test_offline_endpoint_pinned_and_never_leaked(monkeypatch):
    calls, socket = simulate(monkeypatch)
    report = preflight.docker_host()
    assert report["ci_separate"] is True and socket not in str(report)
    assert report["ci_engine"] != report["control_engine"] and "a" * 32 not in str(report)
    assert report["ci_image_id"] == "sha256:" + "c" * 64
    assert len([args for args in calls if "inspect" in args]) == 2
    run = SimpleNamespace(preflight={"docker": report})
    assert preflight.ci_flags(run) == ["--host", socket]
    monkeypatch.delenv("FACTORY_CI_DOCKER_HOST")
    with pytest.raises(Rejected):
        preflight.ci_flags(run)


@pytest.mark.parametrize(
    "bad", ["", "tcp://unsafe:1234", "ssh://host", "unix://relative", "unix:///var/run/other.sock"]
)
def test_no_fallback_for_unavailable_or_shared_endpoint(monkeypatch, bad):
    calls, _ = simulate(monkeypatch)
    monkeypatch.setenv("FACTORY_CI_DOCKER_HOST", bad)
    with pytest.raises(Rejected) as error:
        preflight.docker_host()
    assert not bad or bad not in str(error.value)
    assert not any("inspect" in args for args in calls)


def test_cleanup_never_falls_back_to_control_after_ci_loss(monkeypatch):
    from agensh_factory import isolated_ci
    from agensh_factory.execution import Unconfirmed

    _, socket = simulate(monkeypatch)
    run = SimpleNamespace(id="r" * 32, preflight={"docker": preflight.docker_host()})
    task = SimpleNamespace(id="1" * 32, generation="2" * 32, project_id="3" * 32)
    commands = []

    def docker(*args):
        commands.append(args)
        return "fixture" if len(commands) == 1 else ""

    monkeypatch.setattr(isolated_ci, "docker", docker)
    assert not isolated_ci.remaining(run, task, remove=True)
    assert len(commands) == 3 and all(c[:2] == ("--host", socket) for c in commands)
    assert "label=io.agensh.run=" + run.id in commands[0]
    assert commands[1][2:] == ("container", "rm", "--force", "fixture")
    monkeypatch.delenv("FACTORY_CI_DOCKER_HOST")
    with pytest.raises(Unconfirmed):
        isolated_ci.remaining(run, task, remove=True)
    assert len(commands) == 3


def test_verified_engine_applies_to_snapshot_and_teardown(monkeypatch, repository):
    from agensh_factory import isolated_ci
    from agensh_factory.gitops import resolve

    _, socket = simulate(monkeypatch)
    run = SimpleNamespace(id="4" * 32, preflight={"docker": preflight.docker_host()}, timeout=42)
    attempt = SimpleNamespace(id="1" * 32, generation="2" * 32, project_id="3" * 32)
    calls = []

    def supervise(args, stream):
        calls.append(args)
        assert args[:4] == ["docker", "--host", socket, "run"]
        return 0

    monkeypatch.setattr(isolated_ci, "docker", lambda *args: calls.append(list(args)) or "")
    sha = resolve(repository, "HEAD")
    assert isolated_ci.execute(supervise, run, attempt, repository, sha, ["true"], "check-0") == 0
    assert calls[-1][:4] == ["--host", socket, "container", "ls"]
    run.preflight["docker"]["ci_engine"] = "changed"
    with pytest.raises(Rejected):
        isolated_ci.execute(supervise, run, attempt, repository, sha, ["true"], "check-1")
    assert len(calls) == 2
