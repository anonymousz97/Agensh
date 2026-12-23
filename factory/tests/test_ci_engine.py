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
