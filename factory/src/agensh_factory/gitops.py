"""Bounded Git observations and isolated merges. Source checkouts are read-only."""

import os
import re
import subprocess
from pathlib import Path


class GitError(ValueError):
    pass


def worker_environment():
    """Keep ambient worker credentials out of agent, check and Git subprocesses."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GIT_", "FACTORY_", "GH_", "GITHUB_"))
        and key not in ("SSH_AUTH_SOCK", "SSH_AGENT_PID")
    }
    env["GH_CONFIG_DIR"] = os.devnull
    return env


def git_environment():
    env = worker_environment()
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_REPLACE_OBJECTS="1")
    return env


def git(repository, *args, timeout=30, extra_env=None):
    result = subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "protocol.ext.allow=never",
            "-C",
            str(repository),
            *args,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**git_environment(), **(extra_env or {})},
    )
    if result.returncode:
        raise GitError(result.stderr.strip()[-1500:] or "Git operation failed")
    return result.stdout.strip()


def resolve(repository, ref):
    if not ref or ref.startswith("-") or len(ref) > 200 or any(c in ref for c in "\n\r\x00"):
        raise GitError("Invalid Git revision")
    return git(repository, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")


def validate_repository(value, root):
    path = Path(value).expanduser().resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_dir():
        raise GitError("Repository must be a local directory under FACTORY_REPOSITORY_ROOT")
    if git(path, "rev-parse", "--show-toplevel") != str(path):
        raise GitError("Choose the repository root directory")
    return str(path)


def mirror_path(settings, project):
    return settings.data / "projects" / project.id / "repository.git"


def export_branch(repository, branch, destination, *, revision=None):
    """Create a standalone checkout containing only the integrated branch's history."""
    try:
        destination.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        raise GitError("Export destination already exists. Choose a new path") from None

    head = resolve(repository, revision or f"refs/heads/{branch}")
    object_format = git(repository, "rev-parse", "--show-object-format")
    git(destination, "init", "-q", f"--object-format={object_format}")
    # A clone records the private mirror in origin and its reflogs. Fetch the
    # pinned commit without creating any tracking refs, tags or FETCH_HEAD.
    git(
        destination,
        "fetch",
        "--no-tags",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--",
        str(repository),
        head,
        timeout=120,
    )
    git(destination, "checkout", "-q", "-b", branch, head, timeout=120)
    return head


def create_mirror(settings, project):
    from .sources import source_git

    path = mirror_path(settings, project)
    path.parent.mkdir(parents=True, exist_ok=True)
    source_git(
        settings,
        project,
        path.parent,
        "clone",
        "--bare",
        "--branch",
        project.base_branch,
        "--no-local",
        "--no-hardlinks",
        "--",
        project.repository,
        str(path),
        timeout=120,
    )
    resolve(path, f"refs/heads/{project.base_branch}")
    git(path, "config", "user.name", "Factory Operator")
    git(path, "config", "user.email", "factory@localhost")
    return path


def conflict_check(repository, base, head):
    from .merge_check import simulate

    return simulate(repository, resolve(repository, base), resolve(repository, head))


def integrate(settings, project, attempt):
    """Compare-and-swap integration into the private bare mirror; never push upstream."""
    repository = mirror_path(settings, project)
    current = resolve(repository, project.base_branch)
    if current not in (attempt.base_sha, attempt.head_sha):
        raise GitError("Base branch changed; run a new attempt and acceptance checks against the new base")
    head = resolve(repository, attempt.branch)
    if head != attempt.head_sha:
        raise GitError("Delivery revision changed; review and checks must be repeated")
    if current == head:
        return head  # Reconcile an integration completed before a database commit failed.
    if git(repository, "merge-base", current, head) != current:
        raise GitError("Delivery must descend from its reviewed base")
    # A verified ancestor only needs a fast-forward. The API never attempts a merge.
    git(repository, "update-ref", f"refs/heads/{project.base_branch}", head, current)
    return head


def workspace(settings, project, attempt, *, conflicts=None):
    repository = mirror_path(settings, project)
    base = resolve(repository, "refs/heads/" + project.base_branch)
    if (
        getattr(attempt, "base_sha", None)
        and attempt.base_sha != base
        and not getattr(attempt, "source_sha", None)
    ):
        from .domain import Rejected

        raise Rejected("The previewed base changed before execution. Review the new revision")
    start = base
    pinned = attempt.repair or getattr(attempt, "flow", None)
    checkpoint = (pinned or {}).get("kind") == "checkpoint"
    if checkpoint:
        from .checkpoints import pinned as verify_checkpoint

        verify_checkpoint(settings, project, pinned)
        start = pinned["head_sha"]
    elif pinned:
        from .repairs import verify_pin

        verify_pin(settings, project, pinned)
        start = pinned["head_sha"]
    path = settings.data / "attempts" / attempt.id / "work"
    path.parent.mkdir(parents=True, exist_ok=True)
    git(path.parent, "clone", "--no-local", "--no-hardlinks", "--", str(repository), str(path), timeout=120)
    if checkpoint:
        git(
            path,
            "fetch",
            "--no-tags",
            "--no-write-fetch-head",
            "--no-recurse-submodules",
            "--",
            str(repository),
            start,
            timeout=60,
        )
    branch = "factory/" + attempt.id
    git(path, "config", "user.name", "Factory Worker")
    git(path, "config", "user.email", "worker@localhost")
    if pinned and pinned.get("kind") == "stage" and pinned.get("incoming"):
        from .parallel import merge

        start = merge(path, pinned, conflicts)
    git(path, "checkout", "-b", branch, start)
    return path, base, branch


def safe_check(command):
    if not isinstance(command, list) or not command or len(command) > 64 or not str(command[0]).strip():
        raise ValueError("Checks must be nonempty argument arrays, not shell strings")
    if any(not isinstance(arg, str) or len(arg) > 4000 or "\x00" in arg for arg in command):
        raise ValueError("Invalid acceptance command")
    return command


def redact(value):
    text = re.sub(r"(?i)(bearer\s+|(?:api[_-]?key|password|token)\s*[=:]\s*)\S+", r"\1[redacted]", str(value))
    return re.sub(r"(https?://)[^/@\s]+:[^/@\s]+@", r"\1[redacted]@", text)[:4000]
