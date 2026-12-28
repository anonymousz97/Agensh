"""GitHub.com only. Build both destinations from the validated project binding."""

import math
import os
import re
import subprocess
import time
from contextlib import contextmanager
from threading import Lock
from urllib.parse import quote

import httpx

from .domain import Rejected
from .gitops import GitError, git, worker_environment
from .sources import remote_git

NAME = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}"
SHA = re.compile("[a-f0-9]{40}")


def repository_name(url):
    target = url.removesuffix("/").removesuffix(".git")
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)(" + NAME + ")", target
    )
    if not match or match[1].split("/")[1].lower() in (".", "..", ".git"):
        raise Rejected("Expected a single credential-free github.com remote (HTTPS or Git SSH)")
    return match[1].lower()


def verify_remote(project, config):
    try:
        for flags in ((), ("--push",)):
            url = git(project.repository, "remote", "get-url", *flags, "--all", config["remote"])
            if repository_name(url) != config["repo"].lower():
                raise Rejected("GitHub repository differs from the configured project destination")
    except (GitError, OSError, subprocess.SubprocessError, UnicodeError):
        raise Rejected("Cannot read GitHub remote. Check the registered local clone") from None


def token():
    # Only gh reads the worker profile. A stray CI token must not replace that identity.
    env = worker_environment()
    env.pop("GH_CONFIG_DIR")
    if "GH_CONFIG_DIR" in os.environ:
        env["GH_CONFIG_DIR"] = os.environ["GH_CONFIG_DIR"]
    env["GH_PROMPT_DISABLED"] = "1"
    try:
        result = subprocess.run(
            ["gh", "auth", "token", "--hostname", "github.com"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=12,
            check=True,
            env=env,
        )
        value = result.stdout.decode("ascii").strip()
        if not re.fullmatch(r"[!-~]{1,8192}", value):
            raise ValueError()
        return value
    except (OSError, subprocess.SubprocessError, ValueError):
        raise Rejected("Check GitHub CLI installation and gh auth login on the worker") from None


def number(value):
    return type(value) is int and value > 0


class Refused(Rejected):
    """No write took effect. A retry needs an owner action or a confirmed quota deadline."""

    def __init__(self, method, message, retry_at=None):
        super().__init__(message)
        self.method, self.retry_at = method, retry_at


class RateLimited(Refused):
    def __init__(self, method, retry_at):
        super().__init__(method, "GitHub API rate limit reached. Synchronization deferred", retry_at)


class Quota:
    """All runs on this worker share one GitHub identity."""

    def __init__(self):
        self.until = self.delay = 0
        self.lock = Lock()

    def observe(self, response, now):
        headers = response.headers
        exhausted = headers.get("x-ratelimit-remaining") == "0"
        if (
            response.status_code != 429
            and not exhausted
            and not (
                response.status_code == 403
                and ("retry-after" in headers or "rate limit" in response.text.lower())
            )
        ):
            return

        def seconds(name):
            value = headers.get(name, "")
            return int(value) if re.fullmatch("[0-9]{1,12}", value) else 0

        resume = max(now + seconds("retry-after"), seconds("x-ratelimit-reset") if exhausted else 0)
        with self.lock:
            if resume <= now:
                self.delay = 60 if now > self.until + 900 else min(900, max(60, self.delay * 2))
                resume = now + self.delay
            # Whole seconds round-trip identically through MySQL JSON and DOUBLE.
            # Round up so the scheduler never shortens GitHub's requested wait.
            self.until = max(self.until, math.ceil(resume))

    def check(self, method):
        if self.until > time.time():
            raise RateLimited(method, self.until)


quota = Quota()


class GitHub:
    def __init__(self, client, secret, name):
        self.client = client
        self.name = name
        self.url = f"https://github.com/{name}.git"
        self.auth = {"username": "x-access-token", "password": secret}

    def request(self, method, path, *, params=None, body=None, missing=False):
        endpoint = path if path == "/user" else "/repos/" + self.name + path
        quota.check(method)
        try:
            response = self.client.request(method, endpoint, params=params, json=body)
            quota.observe(response, time.time())
            if response.status_code == 404 and missing:
                return None
            if not response.is_success:
                if response.status_code in (403, 429):
                    quota.check(method)
                if method in ("POST", "PATCH") and response.status_code in (401, 403, 404, 422):
                    raise Refused(
                        method,
                        f"GitHub refused {method} (HTTP {response.status_code}). "
                        "Check repository permissions, draft support and PR state before synchronizing",
                    )
                raise Rejected(
                    f"GitHub {method} returned HTTP {response.status_code}. Check access and revision"
                )
            data = response.json()
            if not isinstance(data, (dict, list)):
                raise ValueError()
            return data
        except Rejected:
            raise
        except (httpx.HTTPError, ValueError):
            raise Rejected("Cannot confirm GitHub response. Refresh before continuing") from None

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def identify(self):
        user = self.get("/user")
        repo = self.get("")
        if (
            not isinstance(user, dict)
            or not number(user.get("id"))
            or not re.fullmatch(r"[a-zA-Z0-9-]{1,100}", user.get("login") or "")
            or not isinstance(repo, dict)
            or not number(repo.get("id"))
            or (repo.get("full_name") or "").lower() != self.name.lower()
            or (repo.get("permissions") or {}).get("push") is not True
            or repo.get("archived")
            or repo.get("disabled")
            or repo.get("allow_merge_commit") is False
        ):
            raise Rejected("GitHub requires push access and merge commits on the configured repository")
        self.identity = dict(
            login=user["login"], user_id=user["id"], repository_id=repo["id"], repo=repo["full_name"]
        )

    def head(self, branch):
        item = self.get("/git/ref/heads/" + quote(branch, safe="/"), missing=True)
        if item is None:
            return None
        obj = item.get("object") or {}
        if (
            item.get("ref") != "refs/heads/" + branch
            or obj.get("type") != "commit"
            or not SHA.fullmatch(obj.get("sha") or "")
        ):
            raise Rejected("GitHub did not confirm the requested branch")
        return obj["sha"]

    def push(self, mirror, sha, branch):
        if not SHA.fullmatch(sha) or not re.fullmatch("factory/[a-f0-9]{32}", branch):
            raise Rejected("Only a pinned GitHub attempt branch may be published")
        ref = "refs/heads/" + branch
        # Empty expected value is atomic create-only, even against a racing fast-forward.
        remote_git(
            mirror,
            self.url,
            self.auth,
            "push",
            "--no-follow-tags",
            "--recurse-submodules=no",
            f"--force-with-lease={ref}:",
            "--",
            self.url,
            f"{sha}:{ref}",
            timeout=90,
        )

    def fetch(self, mirror, sha):
        if not SHA.fullmatch(sha):
            raise Rejected("Invalid GitHub merge commit")
        remote_git(
            mirror,
            self.url,
            self.auth,
            "fetch",
            "--no-tags",
            "--no-recurse-submodules",
            "--no-write-fetch-head",
            "--",
            self.url,
            sha,
            timeout=90,
        )


def client(secret, **kwargs):
    return httpx.Client(
        base_url="https://api.github.com",
        timeout=12,
        trust_env=False,
        follow_redirects=False,
        headers={
            "Authorization": "Bearer " + secret,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
        },
        **kwargs,
    )


@contextmanager
def connect(run, *, preflight=False):
    config = run.github_config or {}
    name, expected = config.get("repo", ""), config.get("identity")
    if not re.fullmatch(NAME, name) or (not preflight and not expected):
        raise Rejected("Missing pinned GitHub destination. Run preflight first")
    quota.check("GET")
    secret = token()
    with client(secret) as http:
        repo = GitHub(http, secret, name)
        repo.identify()
        if expected is not None and expected != repo.identity:
            raise Rejected("GitHub account or repository changed since preflight")
        yield repo


def enabled(project, run):
    config = run.github_config or {}
    desired = {**(project.github_config or {}), "base_branch": project.base_branch}
    if not project.github_config or {k: v for k, v in config.items() if k != "identity"} != desired:
        raise Rejected("GitHub destination changed or disabled. Create a new run")


def preflight(project, run, mirror_sha, *, pinned=False):
    enabled(project, run)
    verify_remote(project, run.github_config)
    with connect(run, preflight=not pinned) as repo:
        if repo.head(project.base_branch) != mirror_sha:
            raise Rejected("GitHub base and mirror differ. Synchronize and verify the base first")
        return repo.identity
