"""Git source registry. Only the host can bind a repository to a credential."""

import json
import os
import re
import shlex
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from .gitops import GitError, git, resolve, validate_repository

ALIAS = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")


def validate_url(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"https?://[a-zA-Z0-9.-]+(?::[0-9]+)?/[a-zA-Z0-9_.~/-]+", value
    ):
        raise GitError("Source requires an explicit, credential-free HTTPS Git URL")
    url = urlsplit(value)
    try:
        valid_port = url.port is None or url.port > 0
    except ValueError:
        valid_port = False
    if (
        (url.scheme != "https" and url.hostname != "127.0.0.1")
        or not valid_port
        or not url.hostname
        or any(part in ("", ".", "..") for part in url.path[1:].split("/"))
    ):
        raise GitError("Invalid registered source host, port or repository path")
    return value


def registry(settings):
    file = settings.data / "sources.json"
    if not file.exists():
        return {}
    try:
        config = json.loads(file.read_text())
    except (OSError, ValueError):
        raise GitError("Cannot load server Git registry") from None
    if not isinstance(config, dict):
        raise GitError("Expected a server Git registry object")
    sources = {}
    for alias, item in config.items():
        if (
            not ALIAS.fullmatch(alias)
            or not isinstance(item, dict)
            or set(item) - {"url", "credential"}
            or (
                "credential" in item
                and (not isinstance(item["credential"], str) or not ALIAS.fullmatch(item["credential"]))
            )
        ):
            raise GitError("Invalid server Git source entry")
        url = validate_url(item.get("url"))
        if url in sources:
            raise GitError("Each Git URL must have a single credential binding")
        sources[url] = (alias, item.get("credential"))
    return sources


def registered(settings, url):
    entry = registry(settings).get(validate_url(url))
    if entry is None:
        raise GitError("Remote is not registered on the Factory host")
    return entry[1]


def credential(settings, ref):
    if not isinstance(ref, str) or not ALIAS.fullmatch(ref):
        raise GitError("Invalid credential reference")
    path = settings.data / "secrets" / (ref + ".json")
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > 65536:
                raise ValueError()
            doc = json.load(stream)
        if (
            not isinstance(doc, dict)
            or set(doc) != {"username", "password"}
            or any(
                not isinstance(v, str) or not v.strip() or any(c in v for c in "\r\n\0") for v in doc.values()
            )
        ):
            raise ValueError()
        return doc
    except (OSError, ValueError):
        raise GitError("Check Git credential availability and private file permissions on the host") from None


def remote_git(directory, url, auth, *args, timeout=30):
    validate_url(url)
    options = {
        "http.followRedirects": "false",
        "credential.useHttpPath": "true",
        "credential.helper": "",
        "protocol.file.allow": "never",
    }
    env = {"GIT_TERMINAL_PROMPT": "0"}
    if auth is not None:
        helper = Path(__file__).with_name("git_credential.py").resolve()
        options["credential.helper"] = "!" + shlex.join([sys.executable, "-I", "-S", str(helper)])
        env.update(FACTORY_GIT_TARGET=url, FACTORY_GIT_CREDENTIAL=json.dumps(auth))
    env["GIT_CONFIG_COUNT"] = str(len(options))
    for n, (key, value) in enumerate(options.items()):
        env[f"GIT_CONFIG_KEY_{n}"] = key
        env[f"GIT_CONFIG_VALUE_{n}"] = value
    try:
        return git(directory, *args, timeout=timeout, extra_env=env)
    except (GitError, subprocess.TimeoutExpired, OSError):
        raise GitError(
            "Remote Git operation failed. Check repository, credentials and branch access"
        ) from None


def source_git(settings, project, directory, *args, timeout=30):
    if "://" not in project.repository:
        return git(directory, *args, timeout=timeout)
    ref = registered(settings, project.repository)
    auth = credential(settings, ref) if ref else None
    return remote_git(directory, project.repository, auth, *args, timeout=timeout)


def source_head(settings, project):
    ref = f"refs/heads/{project.base_branch}"
    if "://" in project.repository:
        result = source_git(
            settings,
            project,
            settings.data,
            "ls-remote",
            "--exit-code",
            "--refs",
            "--",
            project.repository,
            ref,
            timeout=12,
        )
        sha, _, name = result.partition("\t")
        if name != ref or not re.fullmatch(r"[a-f0-9]{40}([a-f0-9]{24})?", sha):
            raise GitError("Cannot resolve a unique remote branch")
        return sha
    repository = validate_repository(project.repository, settings.repository_root)
    if Path(repository) != Path(project.repository):
        raise GitError("Source path changed since registration")
    return resolve(repository, ref)


def prepare_repository(settings, repository, branch):
    if branch.startswith("-") or any(c in branch for c in "\n\r\0"):
        raise GitError("Invalid base branch")
    git(settings.data, "check-ref-format", f"refs/heads/{branch}")
    if "://" in repository:
        registered(settings, repository)
        return repository
    path = validate_repository(repository, settings.repository_root)
    resolve(path, f"refs/heads/{branch}")
    return path
