import os
import subprocess
import tarfile
from types import SimpleNamespace

import pytest

from agensh_factory.gitops import git, resolve
from agensh_factory.models import identifier


def test_snapshot_uses_the_revision_even_when_worktree_and_export_attributes_disagree(repository):
    from agensh_factory.isolated_ci import snapshot

    (repository / ".gitattributes").write_text("README.md export-ignore\n")
    git(repository, "add", ".gitattributes")
    git(repository, "commit", "-qm", "hide from export")
    sha = resolve(repository, "HEAD")
    (repository / "README.md").write_text("local edit")
    (repository / "private.tmp").write_text("secret")
    with snapshot(repository, sha) as stream:
        with tarfile.open(fileobj=stream) as archive:
            assert archive.extractfile("README.md").read() == b"baseline\n"
            assert "private.tmp" not in archive.getnames()
            assert ".git" not in archive.getnames()
    assert (repository / "README.md").read_text() == "local edit"
    assert git(repository, "status", "--porcelain").endswith("?? private.tmp")


@pytest.mark.skipif(os.getenv("FACTORY_TEST_GITEA") != "1", reason="requires Docker")
def test_real_ci_cannot_read_host_secrets_or_use_docker(repository, monkeypatch):
    from agensh_factory.isolated_ci import execute
    from agensh_factory.preflight import docker_host

    run = SimpleNamespace(id=identifier(), preflight={"docker": docker_host()}, timeout=12)
    attempt = SimpleNamespace(id=identifier(), generation=identifier(), project_id=identifier())
    monkeypatch.setenv("CANARY_SECRET", "host only")
    check = [
        "python3",
        "-c",
        """import os,pathlib,socket
assert 'CANARY_SECRET' not in os.environ and os.getuid()!=0
assert not pathlib.Path('/var/run/docker.sock').exists()
assert not pathlib.Path('.git').exists() and pathlib.Path('README.md').is_file()
assert len(pathlib.Path('/proc/net/route').read_text().splitlines())==1
assert all(n=='lo' or pathlib.Path('/sys/class/net',n,'operstate').read_text().strip()=='down' for i,n in socket.if_nameindex())
pathlib.Path('made-by-check').write_text('temporary')
print('inside-ci')""",
    ]

    def supervise(args, stream):
        response = subprocess.run(args, capture_output=True, text=True, stdin=stream, timeout=25)
        return response.returncode, response.stdout + response.stderr

    code, output = execute(supervise, run, attempt, repository, resolve(repository, "HEAD"), check, "check-0")
    assert code == 0, output
    assert "inside-ci" in output and not (repository / "made-by-check").exists()
    code, output = execute(
        supervise,
        run,
        attempt,
        repository,
        resolve(repository, "HEAD"),
        ["python3", "-c", "raise SystemExit(42)"],
        "check-1",
    )
    assert code == 42, output
