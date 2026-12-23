"""Paid calls excluded. Deploy real nested daemons only in a fresh opt-in environment."""

import json
import os
import secrets
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from agensh_factory.gitops import git, resolve

pytestmark = pytest.mark.skipif(
    os.getenv("FACTORY_TEST_DEPLOY") != "1", reason="opt into disposable Linux Compose deployment"
)
STACK = Path(__file__).resolve().parents[1] / "deploy" / "stack.sh"
CHECK = """from pathlib import Path
from contextlib import contextmanager
import os
assert Path("README.md").is_file()
assert os.getuid()==65534 and not Path(".git").exists()
assert len(Path("/proc/net/route").read_text().splitlines())==1
for path in ("/var/run/docker.sock", "/run/ci", "/run/control", "/run/secrets", "/var/lib/factory", "/sources"):
    assert not Path(path).exists()
print("offline check passed")
"""


class Deployment:
    def __init__(self, home, port):
        self.home = home
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("FACTORY_", "COMPOSE_"))},
            "FACTORY_HOME": str(home),
            "FACTORY_PORT": str(port),
        }
        self.url = f"http://127.0.0.1:{port}"

    def stack(self, *args, stdin=None, failed=False, timeout=240):
        result = subprocess.run(
            [str(STACK), *args],
            env=self.env,
            stdin=None if stdin is not None else subprocess.DEVNULL,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        content = result.stdout + result.stderr
        if (result.returncode != 0) != failed:
            for file in (self.home / "secrets").glob("*"):
                content = content.replace(file.read_text().strip(), "[private]")
            pytest.fail(f"stack.sh {args[0]} exited {result.returncode}: {content[-900:]}")
        return content

    @contextmanager
    def client(self, user="operator", password=None):
        secret = password or (self.home / "secrets" / "operator").read_text().strip()
        with httpx.Client(
            base_url=self.url, headers={"X-Factory-Request": "1"}, timeout=15, trust_env=False
        ) as web:
            assert web.get("/readyz").json()["ready"]
            assert 'id="root"' in web.get("/").text
            assert web.post("/api/login", json={"username": user, "password": secret}).status_code == 200
            yield web


def expect_state(client, path, field, wanted, timeout=145):
    until = time.monotonic() + timeout
    while True:
        data = client.get(path).raise_for_status().json()
        if data[field] == wanted:
            return data
        reason = data.get("reason") or data.get("error")
        if not reason and isinstance(data.get("delivery"), dict):
            reason = data["delivery"].get("error")
        if (
            data[field] in ("blocked", "failed", "unknown", "cancelled")
            or time.monotonic() > until
            or (wanted == "accepted" and data[field] == "review" and reason)
        ):
            pytest.fail(f"Expected {wanted}, got {data[field]}: {reason}")
        time.sleep(0.7)


def inspect_services(host):
    config = host.stack("compose", "config", "--format", "json")
    for path in (host.home / "secrets").glob("*"):
        if path.read_text().strip() in config:
            pytest.fail("Unexpected inline credential")
    services = json.loads(config)["services"]
    assert set(services) == {"worker", "api", "ci", "control", "db"}
    assert {name for name, svc in services.items() if svc.get("ports")} == {"api"}
    assert services["api"]["ports"][0]["host_ip"] == "127.0.0.1"
    assert services["ci"]["network_mode"] == "none"
    for service in ("control", "ci"):
        assert not services[service].get("secrets")
        assert all(v["type"] == "volume" for v in services[service]["volumes"])
        host.stack("compose", "exec", "-T", service, "sh", "-ec", "! netstat -lnt | grep -E ':(2375|2376) '")
    for service in ("api", "worker"):
        assert services[service]["cap_drop"] == ["ALL"] and not services[service].get("privileged")
        assert services[service]["read_only"]
        assert next(v for v in services[service]["volumes"] if v["target"] == "/sources")["read_only"]
        host.stack(
            "compose",
            "exec",
            "-T",
            service,
            "sh",
            "-ec",
            'test "$(id -u)" != 0; test ! -e /var/run/docker.sock; test ! -e /run/secrets/bootstrap',
        )
    host.stack(
        "compose",
        "exec",
        "-T",
        "api",
        "sh",
        "-ec",
        "! command -v docker; ! command -v codex; test ! -e /run/control; test ! -e /run/ci",
    )
    host.stack(
        "compose",
        "exec",
        "-T",
        "worker",
        "python",
        "-c",
        "from agensh_factory.config import Settings; from agensh_factory.preflight import linux_sandbox; linux_sandbox(Settings.load(),'codex')",
    )
    assert "in use" in host.stack("admin", "migrate", failed=True)


def fixture_repo(host, name):
    repo = host.home / "sources" / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Factory deployment")
    git(repo, "config", "user.email", "test@localhost")
    (repo / "README.md").write_text("Initial revision\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Initial revision")
    return repo


def strict_delivery(host):
    repo = fixture_repo(host, "strict-" + secrets.token_hex(4))
    user = "peer-" + secrets.token_hex(4)
    password = secrets.token_urlsafe(24)
    host.stack("admin", "add-user", user, "--password-stdin", stdin=password + "\n")
    with host.client() as web, host.client(user, password) as peer:
        project = (
            web.post(
                "/api/projects",
                json={
                    "name": "Linux delivery " + repo.name,
                    "repository": "/sources/" + repo.name,
                    "require_pr": True,
                    "checks": [["python3", "-c", CHECK]],
                },
            )
            .raise_for_status()
            .json()
        )
        root = "/api/projects/" + project["id"]
        assert peer.get(root + "/git").status_code == 403
        web.put(root + "/members/" + user, json={"role": "owner"}).raise_for_status()
        run = (
            web.post(
                root + "/runs",
                json={"name": "Dedicated engines", "runtime": "checks", "delivery": "gitea", "timeout": 60},
            )
            .raise_for_status()
            .json()
        )
        path = root + "/runs/" + run["id"]

        def command(action):
            current = web.get(path).raise_for_status().json()
            response = web.post(
                path + "/commands",
                json={
                    "version": current["version"],
                    "action": action,
                    "idempotency_key": "deployment-" + action,
                },
            )
            assert response.status_code == 202

        command("start")
        active = expect_state(web, path, "state", "running")
        images = active["preflight"]["docker"]
        assert images["ci_separate"] and images["control_engine"] != images["ci_engine"]
        (repo / "change.txt").write_text("Verified revision\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "Add release test")
        sha = resolve(repo, "HEAD")
        source = web.get(root + "/source").raise_for_status().json()
        queued = (
            web.post(
                root + "/sync",
                json={
                    "base_sha": source["base_sha"],
                    "source_sha": sha,
                    "run_id": run["id"],
                    "idempotency_key": "release-sync-1",
                },
            )
            .raise_for_status()
            .json()
        )
        attempt = root + "/attempts/" + queued["id"]
        review = expect_state(web, attempt, "status", "review")
        assert review["head_sha"] == sha
        assert review["delivery"]["base_checks"][0]["head_sha"] == source["base_sha"]
        assert review["checks"][0]["source"] == "docker" and review["checks"][0]["exit_code"] == 0
        evidence = peer.get(attempt + "/evidence").raise_for_status().json()
        assert {item["kind"] for item in evidence["checks"]} == {"base", "head"}
        for item in evidence["checks"]:
            assert "offline check passed" in peer.get(attempt + "/evidence/" + item["id"]).json()["text"]
        decision = {"reason": "Reviewed source change and both exact revisions", "head_sha": sha}
        assert web.post(attempt + "/accept", json=decision).status_code == 409
        assert peer.post(attempt + "/accept", json=decision).status_code == 202
        accepted = expect_state(web, attempt, "status", "accepted")
        assert accepted["delivery"]["receipt"]["merge_sha"] == sha
        command("stop")
        expect_state(web, path, "state", "stopped")
        assert resolve(repo, "HEAD") == sha and not git(repo, "status", "--porcelain")
        assert web.get(root + "/git").json()["base_sha"] == sha
        assert web.get(root + "/progress").json()["accepted"] == 1
        assert not host.stack("compose", "exec", "-T", "ci", "docker", "ps", "-aq").strip()
        assert not host.stack("compose", "exec", "-T", "control", "docker", "ps", "-aq").strip()
        print(f"Accepted {queued['id']} PR #{accepted['delivery']['pull']} SHA {sha}")
        return root, attempt, sha


def upgrade_fixture(host):
    repo = fixture_repo(host, "legacy")
    with host.client() as web:
        project = (
            web.post(
                "/api/projects",
                json={
                    "name": "Before upgrade",
                    "repository": "/sources/" + repo.name,
                    "checks": [["python3", "-c", "print('legacy check')"]],
                },
            )
            .raise_for_status()
            .json()
        )
        root = "/api/projects/" + project["id"]
        task = (
            web.post(root + "/tasks", json={"title": "Persist me", "criteria": "Check and review"})
            .raise_for_status()
            .json()
        )
        command = (
            web.post(
                root + "/tasks/" + task["id"] + "/dispatch",
                json={"version": task["version"], "runtime": "checks", "idempotency_key": "legacy-checks-1"},
            )
            .raise_for_status()
            .json()
        )
        attempt = root + "/attempts/" + command["id"]
        expect_state(web, attempt, "status", "review")
        sha = resolve(repo, "HEAD")
        web.post(
            attempt + "/accept", json={"head_sha": sha, "reason": "Verified legacy fixture"}
        ).raise_for_status()
    host.stack("stop")
    # Only the fresh deployment created below, with one synthetic project.
    host.stack(
        "compose",
        "run",
        "--rm",
        "-T",
        "--no-deps",
        "--entrypoint",
        "python",
        "api",
        "-",
        stdin="""
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from agensh_factory.config import Settings
from agensh_factory.db import connect
url = Settings.load().database_url
engine,_=connect(url)
with engine.connect() as db:
    assert db.execute(text("SELECT name FROM projects")).all()==[("Before upgrade",)]
engine.dispose()
config = Config()
config.set_main_option("script_location","src/agensh_factory/migrations")
config.set_main_option("sqlalchemy.url",url.replace("%","%%"))
command.downgrade(config,"0003")
with engine.connect() as db:
    assert db.scalar(text("SELECT version_num FROM alembic_version"))=="0003"
    assert db.scalar(text("SELECT title FROM tasks"))=="Persist me"
""",
    )
    host.stack("bootstrap")
    host.stack("admin", "migrate")
    host.stack("start")
    with host.client() as web:
        assert web.get(root + "/progress").json()["accepted"] == 1
        assert web.get(attempt).json()["head_sha"] == sha
        assert web.get(root + "/tasks/" + task["id"]).json()["accepted_attempt_id"] == command["id"]
    print("Upgraded schema 0003 and verified legacy task, review, SHA and acceptance")


def verify_recovery_namespace(host, root):
    # A new container sees a different set of PIDs even when it has access to
    # the same files. Only the actual worker can verify a surviving group.
    fixture = """
import subprocess,sys,time
from agensh_factory.config import Settings
from agensh_factory.db import connect
from agensh_factory.models import Attempt,Task,identifier
from agensh_factory.assignment import identity
from agensh_factory.execution import private_json
s=Settings.load()
engine,sessions=connect(s.database_url)
with sessions.begin() as db:
    task=Task(project_id=sys.argv[1],title="Worker group",criteria="Group must stop",status="blocked",version=4)
    db.add(task)
    db.flush()
    row=Attempt(task_id=task.id, project_id=task.project_id, runtime="checks", idempotency_key=identifier(),
        status="unknown",slot=1,generation=identifier(),request_version=1,received_at=time.time())
    db.add(row)
    db.flush()
    directory=s.data/"attempts"/row.id
    directory.mkdir(parents=True)
    private_json(directory/"execution.receipt",identity(row))
    child=subprocess.Popen(["sh","-c",'for i in $(seq 1 100); do test -e release && exit 0; sleep 0.3; done'],
                           cwd=directory, start_new_session=True, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    private_json(directory/"process.json",dict(pid=child.pid,generation=row.generation))
    print(row.id)
"""
    key = host.stack(
        "compose", "exec", "-T", "worker", "python", "-", root.split("/")[-1], stdin=fixture
    ).strip()
    assert len(key) == 32
    args = (key, "--confirm-stopped", "--reason", "Checked the disposable process group")
    try:
        assert "stack.sh recover" in host.stack("admin", "recover", *args, failed=True)
        result = host.stack("recover", *args, failed=True)
        assert "still alive" in result
    finally:
        (host.home / "data" / "attempts" / key / "release").touch()
    host.stack("recover", *args)
    with host.client() as web:
        assert web.get(root + "/attempts/" + key).json()["status"] == "failed"


def verify_persistence(host, root, attempt, sha):
    verify_recovery_namespace(host, root)
    host.stack("stop")
    host.stack("admin", "backup", "/archives/drill")
    host.stack("admin", "verify-backup", "/archives/drill")
    host.stack("down")
    host.stack("start")
    with host.client() as web:
        assert web.get(root + "/progress").json()["accepted"] == 1
        assert web.get(root + "/git").json()["base_sha"] == sha
        assert web.get(attempt).json()["delivery"]["receipt"]["merge_sha"] == sha
        assert web.get("/api/system").json()["runner_online"]
    logs = host.stack("compose", "logs", "--no-color")
    for path in (host.home / "secrets").glob("*"):
        if path.read_text().strip() in logs:
            pytest.fail("Secret in service output")


def test_clean_compose_deployment_upgrade_and_strict_delivery(tmp_path):
    # Never run this drill against an existing deployment, even if env vars are set.
    home = tmp_path / "disposable"
    assert not home.exists()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        host = Deployment(home, s.getsockname()[1])
    try:
        host.stack("init", timeout=1200)
        inspect_services(host)
        host.stack("init", failed=True)
        upgrade_fixture(host)
        verify_persistence(host, *strict_delivery(host))
    finally:
        if (home / "instance").is_file():
            host.stack("compose", "down", "--volumes", "--rmi", "local")
