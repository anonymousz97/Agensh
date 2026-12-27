"""Compare recorded Git branch tips using local, read-only observations."""

import re
from dataclasses import dataclass
from os import fsdecode, read
from pathlib import Path
from selectors import EVENT_READ, DefaultSelector
from stat import S_ISREG
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired
from time import monotonic

from .gitops import git, git_environment, mirror_path

_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_READ_TIMEOUT = 5
_OUTPUT_LIMIT = 64 * 1024
_OFFLINE = {
    "GIT_ALLOW_PROTOCOL": "",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_GRAFT_FILE": "/dev/null",
}


def _read(repository, *args, **env):
    try:
        return git(
            repository,
            "-c",
            "core.commitGraph=false",
            *args,
            timeout=_READ_TIMEOUT,
            extra_env={**_OFFLINE, **env},
        )
    except (OSError, ValueError, TimeoutExpired):
        return None


def _read_bytes(path, *args):
    # Ref names and paths need their original bytes. Use a bounded pipe with no
    # temporary files for these observations.
    command = ["git", "--no-pager", "-c", "core.hooksPath=/dev/null", "-C", str(path), *args]
    deadline = monotonic() + _READ_TIMEOUT
    try:
        with (
            DefaultSelector() as ready,
            Popen(
                command, stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL, env={**git_environment(), **_OFFLINE}
            ) as child,
        ):
            try:
                ready.register(child.stdout, EVENT_READ)
                output = bytearray()
                while len(output) <= _OUTPUT_LIMIT:
                    remaining = deadline - monotonic()
                    if remaining <= 0 or not ready.select(remaining):
                        return None
                    chunk = read(child.stdout.fileno(), _OUTPUT_LIMIT + 1 - len(output))
                    if not chunk:
                        if child.wait(timeout=max(0, deadline - monotonic())) == 0 and output.endswith(b"\n"):
                            return bytes(output[:-1])
                        return None
                    output.extend(chunk)
            finally:
                if child.poll() is None:
                    child.kill()
    except (OSError, ValueError, TimeoutExpired):
        pass
    return None


@dataclass(frozen=True)
class _Repository:
    path: Path
    objects: Path
    shallow: bool
    object_format: str
    git_dir: str

    def read(self, *args, **env):
        return _read(self.path, self.git_dir, *args, **env)


def _inspect(path, *, mirror=False):
    git_dir = "--git-dir=." if mirror else "--git-dir=.git"
    info = _read_bytes(
        path,
        git_dir,
        "rev-parse",
        "--path-format=absolute",
        "--git-path",
        "objects",
        "--is-shallow-repository",
        "--show-object-format",
    )
    if info is None:
        return None
    fields = info.rsplit(b"\n", 2)
    if len(fields) != 3:
        return None
    objects, shallow, object_format = fields
    objects = Path(fsdecode(objects))
    if not objects.is_absolute():
        return None
    # Git would recursively follow this file to stores outside the selected pair.
    try:
        if not objects.is_dir():
            return None
        alternates = (objects / "info" / "alternates").lstat()
    except FileNotFoundError:
        pass
    except OSError:
        return None
    else:
        if not S_ISREG(alternates.st_mode) or alternates.st_size:
            return None
    return _Repository(path, objects, shallow != b"false", fsdecode(object_format), git_dir)


def _source(settings, repository):
    if "://" in repository:
        return None
    try:
        # Apply the same root and top-level checks as gitops.validate_repository
        # while preserving the path bytes printed by Git.
        path = Path(repository).expanduser().resolve()
        if (
            path != Path(repository)
            or not path.is_relative_to(settings.repository_root.resolve())
            or not path.is_dir()
        ):
            return None
        top_level = _read_bytes(path, "rev-parse", "--show-toplevel")
        if top_level is not None and fsdecode(top_level) == str(path):
            return _inspect(path)
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _tracking_ref(value):
    if value and value.startswith(b"refs/remotes/"):
        try:
            return value.decode()
        except UnicodeError:
            pass
    return None


def _tip(repo, ref, *, upstream=False):
    if repo is None or ref is None:
        return None, None
    fields = "%(refname)%09%(objectname)%09%(objecttype)"
    if upstream:
        fields += "%09%(upstream)"
    row = _read_bytes(repo.path, repo.git_dir, "for-each-ref", "--count=1", f"--format={fields}", "--", ref)
    if row:
        values = row.split(b"\t")
        if len(values) != (4 if upstream else 3):
            return None, None
        name, sha, kind, *tracking = values
        if fsdecode(name) == ref and kind == b"commit":
            sha = fsdecode(sha)
            if _SHA.fullmatch(sha):
                return sha, _tracking_ref(tracking[0]) if upstream else None
    return None, None


def _alternate(objects):
    # Git accepts C-quoted entries in its path list, including paths with colons.
    escaped = str(objects).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def _relationship(left, right, repo, other=None):
    unknown = dict(state="unknown", ahead=None, behind=None, common_sha=None)
    if not left or not right:
        return unknown
    if left == right:
        return dict(state="same", ahead=0, behind=0, common_sha=left)
    if repo.shallow or (other and (other.shallow or other.object_format != repo.object_format)):
        return unknown

    env = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": _alternate(other.objects)} if other else {}
    counts = repo.read("rev-list", "--left-right", "--count", f"{left}...{right}", "--", **env)
    if counts is None or not re.fullmatch(r"[0-9]+\t[0-9]+", counts):
        return unknown
    ahead, behind = map(int, counts.split())
    common = repo.read("merge-base", left, right, **env)
    if common and _SHA.fullmatch(common):
        state = "diverged" if ahead and behind else "ahead" if ahead else "behind"
        return dict(state=state, ahead=ahead, behind=behind, common_sha=common)

    # A failed merge-base alone cannot distinguish separate roots from a broken read.
    union = repo.read("rev-list", "--count", left, right, "--", **env)
    if union == str(ahead + behind):
        return dict(state="unrelated", ahead=ahead, behind=behind, common_sha=None)
    return unknown


def compare(settings, project):
    """Return the observed tips and the left/right ancestry of each pair.

    If the local branch is missing, Git resolves its configured upstream.
    For a symbolic remote-tracking ref, this returns the target's full ref
    name as ``upstream_ref`` and its observed commit as ``upstream_sha``.
    """
    mirror = _inspect(mirror_path(settings, project), mirror=True)
    source = _source(settings, project.repository)
    ref = f"refs/heads/{project.base_branch}"
    mirror_sha, _ = _tip(mirror, ref)
    source_sha, upstream_ref = _tip(source, ref, upstream=True)
    if source is not None and source_sha is None:
        # The tracking configuration can outlive the ref under refs/heads/.
        tracking = _read_bytes(
            source.path,
            source.git_dir,
            "rev-parse",
            "--symbolic-full-name",
            "--verify",
            "--end-of-options",
            f"{project.base_branch}@{{upstream}}",
        )
        upstream_ref = _tracking_ref(tracking)
    upstream_sha, _ = _tip(source, upstream_ref)
    if upstream_ref and not upstream_sha and source.read("check-ref-format", upstream_ref) is None:
        upstream_ref = None

    return {
        "mirror_sha": mirror_sha,
        "source_sha": source_sha,
        "upstream_sha": upstream_sha,
        "upstream_ref": upstream_ref,
        "mirror_source": _relationship(mirror_sha, source_sha, mirror, source),
        "mirror_upstream": _relationship(mirror_sha, upstream_sha, mirror, source),
        "source_upstream": _relationship(source_sha, upstream_sha, source),
    }
