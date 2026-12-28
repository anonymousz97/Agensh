"""Run the declared command on an immutable checkout in a disposable, offline Linux container."""

import re
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .domain import Rejected
from .execution import Unconfirmed
from .gitops import git
from .preflight import ci_flags
from .stack import docker

# This is PID 1 in the CI container. Its own timeout survives the loss of the Docker client.
CHECK = """import subprocess,sys,tarfile
try:
    with tarfile.open(fileobj=sys.stdin.buffer,mode="r|") as archive:
        archive.extractall(filter="data")
    result=subprocess.run(sys.argv[2:],stdin=subprocess.DEVNULL,timeout=int(sys.argv[1]))
    sys.exit(result.returncode if result.returncode >= 0 else 128 - result.returncode)
except subprocess.TimeoutExpired:
    sys.exit(124)
except (OSError, ValueError, tarfile.TarError) as error:
    print("CI setup or command invocation failed:", type(error).__name__, file=sys.stderr)
    sys.exit(125)
"""


@contextmanager
def snapshot(repository, sha):
    """A fresh index avoids ignored files, workspace drift and git archive's export-ignore."""
    with tempfile.TemporaryDirectory(prefix="agensh-check-") as temp, tempfile.TemporaryFile() as stream:
        checkout = Path(temp) / "tree"
        checkout.mkdir()
        env = {"GIT_INDEX_FILE": str(Path(temp) / "index")}
        git(repository, "read-tree", sha, extra_env=env)
        if any(
            line.startswith("160000 ")
            for line in git(repository, "ls-files", "--stage", extra_env=env).splitlines()
        ):
            raise Rejected("The offline CI image requires a repository without Git submodules")
        git(
            repository,
            "checkout-index",
            "--all",
            "--prefix=" + str(checkout) + "/",
            extra_env=env,
            timeout=60,
        )
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for entry in checkout.iterdir():
                archive.add(entry, arcname=entry.name)
                if stream.tell() > 384 * 1024**2:
                    raise Rejected("CI checkout exceeds 384 MiB")
        stream.seek(0)
        yield stream


def remaining(run, attempt, *, remove=False):
    def ids():
        return docker(
            *flags,
            "container",
            "ls",
            "--all",
            "-q",
            "--filter",
            "label=io.agensh.run=" + run.id,
            "--filter",
            "label=io.agensh.attempt=" + attempt.id,
            "--filter",
            "label=io.agensh.generation=" + attempt.generation,
            "--filter",
            "label=io.agensh.project=" + attempt.project_id,
        ).splitlines()

    try:
        flags = ci_flags(run)
        active = ids()
        if remove and active:
            docker(*flags, "container", "rm", "--force", *active)
            active = ids()
        return active
    except Rejected as error:
        raise Unconfirmed("Cannot verify isolated CI shutdown. Inspect Docker before retry") from error


def execute(supervise, run, attempt, repository, sha, check, phase):
    image = run.preflight["docker"]["ci_image_id"]
    if not re.fullmatch("sha256:[a-f0-9]{64}", image):
        raise Rejected("The CI image was not verified")
    args = [
        "docker",
        *ci_flags(run),
        "run",
        "--rm",
        "--interactive",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=768m",
        "--cpus=1",
        "--pids-limit=128",
        "--tmpfs",
        "/tmp:rw,nosuid,size=96m,mode=1777",
        "--tmpfs",
        "/work:rw,exec,nosuid,size=512m,mode=1777",
        "--workdir=/work",
        "--user=65534:65534",
        "--env=HOME=/tmp",
        "--label=io.agensh.project=" + attempt.project_id,
        "--label=io.agensh.run=" + run.id,
        "--label=io.agensh.attempt=" + attempt.id,
        "--label=io.agensh.generation=" + attempt.generation,
        "--name=agensh-ci-" + attempt.id + "-" + phase,
        "--entrypoint=python3",
        image,
        "-I",
        "-c",
        CHECK,
        str(run.timeout),
        *check,
    ]
    with snapshot(repository, sha) as stream:
        try:
            return supervise(args, stream)
        finally:
            if remaining(run, attempt, remove=True):
                raise Unconfirmed("Isolated CI container still present. Reconcile before retry")


def run_suite(runner, run, attempt, path, sha, *, base=False):
    from .evidence import check_excerpt

    results = []
    for index, check in enumerate(run.checks):
        phase = ("base-check-" if base else "check-") + str(index)

        def supervise(args, stream, name=phase):
            return runner.process(attempt.id, args, path, name, attempt.generation, archive=stream)

        code, output = execute(supervise, run, attempt, path, sha, check, phase)
        results.append(
            dict(
                command=check,
                exit_code=code,
                head_sha=sha,
                output=check_excerpt(output),
                source="docker",
                image_id=run.preflight["docker"]["ci_image_id"],
            )
        )
        if not base and getattr(attempt, "worker_checkpoint", None):
            from .checkpoints import progress

            progress(runner, attempt, index, code)
    return results
