"""Live URLs and identities are never supplied by the task or followed from PR payloads."""

import subprocess
from types import SimpleNamespace

import httpx
import pytest
from test_ci_engine import simulate
from test_github_config import CONFIG

from agensh_factory import github_forge as forge
from agensh_factory import preflight
from agensh_factory.domain import Rejected
from agensh_factory.gitops import git, resolve


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/Demo/Widgets.git",
        "git@github.com:demo/widgets.git",
        "ssh://git@github.com/demo/widgets",
        "https://github.com/demo/widgets/",
    ],
)
def test_parse_github_https_and_ssh(url):
    assert forge.repository_name(url) == "demo/widgets"


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com.fake/demo/widgets.git",
        "http://github.com/demo/widgets",
        "https://user:TOKEN@github.com/demo/widgets",
        "ssh://bad@github.com/demo/widgets",
        "git@github.com:../demo/widgets.git",
        "https://github.com/demo/widgets?access_token=TOKEN",
        "https://github.com/demo/widgets#TOKEN",
        "https://github.com/%2e%2e/widgets",
        "https://github.com/demo/.git",
        "ext::git",
        "file:///demo/widgets",
        "https://github.com/demo/widgets\nhttps://github.com/demo/widgets",
    ],
)
def test_invalid_or_ambiguous_targets_never_echo_input(url):
    with pytest.raises(Rejected) as error:
        forge.repository_name(url)
    assert "TOKEN" not in str(error.value)


def test_mismatched_push_config_is_refused(repository):
    project = SimpleNamespace(repository=str(repository))
    git(repository, "remote", "add", "origin", "git@github.com:demo/widgets.git")
    forge.verify_remote(project, CONFIG)
    git(repository, "remote", "set-url", "--push", "origin", "https://github.com/demo/wrong")
    with pytest.raises(Rejected):
        forge.verify_remote(project, CONFIG)


def test_identity_is_pinned_and_http_errors_hide_credentials(monkeypatch):
    profile = dict(id=3, login="publisher")
    repo = dict(id=9, full_name=CONFIG["repo"], permissions={"push": True}, allow_merge_commit=True)
    token = "do-not-leak"

    def reply(request):
        assert request.url.host == "api.github.com"
        assert request.headers["authorization"] == "Bearer " + token
        if request.url.path == "/user":
            return httpx.Response(200, json=profile)
        if request.url.path == "/repos/demo/widgets":
            return httpx.Response(200, json=repo)
        return httpx.Response(403, text=token)

    original = httpx.Client
    monkeypatch.setattr(forge, "token", lambda: token)
    monkeypatch.setattr(
        forge.httpx, "Client", lambda **kwargs: original(transport=httpx.MockTransport(reply), **kwargs)
    )
    run = SimpleNamespace(github_config={**CONFIG, "base_branch": "main"})
    with pytest.raises(Rejected):
        with forge.connect(run):
            pass
    with forge.connect(run, preflight=True) as remote:
        assert remote.identity == dict(login="publisher", user_id=3, repository_id=9, repo="demo/widgets")
        run.github_config["identity"] = remote.identity
        with pytest.raises(Rejected) as error:
            remote.head("main")
        assert "403" in str(error.value) and token not in str(error.value)
    with forge.connect(run):
        pass
    for item, key, wrong in [
        (profile, "id", 7),
        (repo, "id", 8),
        (profile, "login", "other"),
        (repo, "full_name", "demo/no"),
        (repo, "permissions", {"push": False}),
        (repo, "archived", True),
    ]:
        old = item.get(key)
        item[key] = wrong
        with pytest.raises(Rejected):
            with forge.connect(run):
                pass
        item[key] = old


def test_gh_is_noninteractive_and_does_not_expose_output(monkeypatch):
    def fail(args, **kwargs):
        assert args == ["gh", "auth", "token", "--hostname", "github.com"]
        assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["timeout"] <= 15
        raise subprocess.CalledProcessError(1, args, output=b"token-private", stderr=b"token-private")

    monkeypatch.setattr(forge.subprocess, "run", fail)
    with pytest.raises(Rejected) as error:
        forge.token()
    assert "token-private" not in str(error.value)


def test_github_quota_respects_retry_after_reset_and_secondary_limits():
    budget = forge.Quota()
    reset = httpx.Response(403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1430"})
    budget.observe(reset, 1000)
    assert budget.until == 1430
    budget.observe(httpx.Response(429, headers={"Retry-After": "85"}), 1430)
    assert budget.until == 1515
    secondary = httpx.Response(403, json={"message": "You have exceeded a secondary rate limit"})
    budget.observe(secondary, 1515)
    assert budget.until >= 1575
    first = budget.until - 1515
    at = budget.until
    budget.observe(secondary, at)
    assert budget.until - at >= first * 2
    normal = forge.Quota()
    normal.observe(httpx.Response(403, text="Requires access"), 1000)
    assert not normal.until


def test_github_quota_rounds_deadlines_up_for_json_and_double_storage():
    # MySQL 8.4 reads 1798428082.7761207 back as 1798428082.776121 in JSON.
    now = 1_798_427_902.7761207
    budget = forge.Quota()
    budget.observe(httpx.Response(429, headers={"Retry-After": "180"}), now)
    assert budget.until == 1_798_428_083
    budget.observe(httpx.Response(429), budget.until + 0.25)
    assert budget.until == 1_798_428_144


def test_github_ci_preflight_only_needs_ci_image(monkeypatch):
    calls, _ = simulate(monkeypatch)
    result = preflight.docker_host(ci_only=True)
    assert result["ci_image_id"] and "gitea_image_id" not in result
    assert all("compose" not in args and preflight.GITEA_IMAGE not in args for args in calls)


def test_git_transport_only_creates_the_attempt_ref(repository, tmp_path, monkeypatch):
    bare = tmp_path / "destination.git"
    git(tmp_path, "clone", "--bare", str(repository), str(bare))
    sha = resolve(repository, "HEAD")

    def transport(directory, url, credentials, *args, **kwargs):
        assert url == "https://github.com/demo/widgets.git" and credentials["password"] == "PRIVATE"
        assert "PRIVATE" not in str(args)
        return git(directory, *(str(bare) if arg == url else arg for arg in args))

    monkeypatch.setattr(forge, "remote_git", transport)
    remote = forge.GitHub(None, "PRIVATE", CONFIG["repo"])
    with pytest.raises(Rejected):
        remote.push(repository, sha, "main")
    ref = "factory/" + "a" * 32
    remote.push(repository, sha, ref)
    assert resolve(bare, ref) == sha
    git(repository, "commit", "--allow-empty", "-qm", "new")
    with pytest.raises(ValueError):
        remote.push(repository, resolve(repository, "HEAD"), ref)
    assert resolve(bare, ref) == resolve(bare, "main") == sha


def test_credentials_stay_out_of_provider_probes_and_worker_auth_uses_gh_profile(monkeypatch):
    import os
    import sys

    from agensh_factory import antigravity

    for key in ("GH_TOKEN", "GITHUB_TOKEN", "SSH_AUTH_SOCK", "FACTORY_SIGNING_KEY"):
        monkeypatch.setenv(key, "private-value")
    monkeypatch.setenv("GH_CONFIG_DIR", "/tmp/gh-worker-profile")
    script = "import os; print('private-value' in os.environ.values(), os.getenv('GH_CONFIG_DIR'))"
    assert preflight.output([sys.executable, "-c", script], "test") == "False " + os.devnull
    assert antigravity.environment(antigravity.DEFAULT)["GH_CONFIG_DIR"] == os.devnull

    def token(args, **kwargs):
        assert "private-value" not in kwargs["env"].values()
        assert kwargs["env"]["GH_CONFIG_DIR"] == "/tmp/gh-worker-profile"
        return SimpleNamespace(stdout=b"scoped-credential\n")

    monkeypatch.setattr(forge.subprocess, "run", token)
    assert forge.token() == "scoped-credential"
