"""Bounded Git observations and isolated merges. Source checkouts are read-only."""

import os
import re
import subprocess
from pathlib import Path


class GitError(ValueError):
    pass


def git_environment():
    env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "FACTORY_"))}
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


def inventory(repository, branch, limit=80):
    base = resolve(repository, branch)
    branches = []
    for line in git(
        repository, "for-each-ref", "--count=200", "--format=%(refname:short)\t%(objectname)", "refs/heads"
    ).splitlines():
        name, sha = line.split("\t")
        behind, ahead = git(repository, "rev-list", "--left-right", "--count", f"{base}...{sha}").split()
        branches.append(dict(name=name, sha=sha, ahead=int(ahead), behind=int(behind)))
    commits = []
    for line in git(
        repository, "log", "--all", "--topo-order", f"--max-count={limit}", "--format=%H%x09%P%x09%at%x09%s"
    ).splitlines():
        sha, parents, stamp, subject = line.split("\t", 3)
        commits.append(dict(sha=sha, parents=parents.split(), timestamp=int(stamp), subject=subject))
    return dict(
        base_sha=base,
        branches=branches,
        commits=commits,
        limit=limit,
        worktrees=git(repository, "worktree", "list", "--porcelain"),
        source="factory-mirror",
    )


def diff(repository, base, head):
    left, right = resolve(repository, base), resolve(repository, head)
    output = git(repository, "diff", "--no-ext-diff", "--no-textconv", "--stat", left, right)
    patch = git(repository, "diff", "--no-ext-diff", "--no-textconv", "--unified=3", left, right)
    return dict(
        base_sha=left, head_sha=right, stat=output, patch=patch[:150000], truncated=len(patch) > 150000
    )


def conflict_check(repository, base, head):
    left, right = resolve(repository, base), resolve(repository, head)
    # merge-tree writes Git objects in the factory mirror only; never checks out source files.
    process = subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-C",
            str(repository),
            "merge-tree",
            "--write-tree",
            "--name-only",
            left,
            right,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env=git_environment(),
    )
    files = []
    if process.returncode == 1:
        lines = process.stdout.splitlines()
        for line in lines[1:]:
            if not line:
                break
            files.append(line)
    status = "clean" if process.returncode == 0 else "confirmed" if files else "git_error"
    return dict(
        base_sha=left,
        head_sha=right,
        status=status,
        files=files,
        error=(process.stderr[:1500] or "Merge failed without unmerged paths")
        if status == "git_error"
        else None,
    )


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
    if conflict_check(repository, current, head)["status"] != "clean":
        raise GitError("Delivery has an integration conflict")
    git(repository, "update-ref", f"refs/heads/{project.base_branch}", head, current)
    return head


def workspace(settings, project, attempt):
    repository = mirror_path(settings, project)
    base = resolve(repository, project.base_branch)
    path = settings.data / "attempts" / attempt.id / "work"
    path.parent.mkdir(parents=True, exist_ok=True)
    git(path.parent, "clone", "--no-local", "--no-hardlinks", "--", str(repository), str(path), timeout=120)
    branch = "factory/" + attempt.id
    git(path, "checkout", "-b", branch, base)
    git(path, "config", "user.name", "Factory Worker")
    git(path, "config", "user.email", "worker@localhost")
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
