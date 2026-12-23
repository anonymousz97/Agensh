import base64
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from forge import forge  # noqa: F401

from agensh_factory.api import create_app
from agensh_factory.execution import private_json
from agensh_factory.gitops import git
from agensh_factory.runner import Runner


def test_reject_unconfigured_urls_and_inline_credentials(client, settings, repository):
    urls = [
        "file://" + str(repository),
        "ssh://git@localhost/private",
        "https://user:NOT-A-SECRET@outside.invalid/x.git",
        "https://outside.invalid/a.git",
        "http://169.254.169.254/metadata",
        "https://outside.invalid/repo.git?token=NOT-A-SECRET",
        "ext::echo unsafe",
        "../" + repository.name,
    ]
    for url in urls:
        reply = client.post("/api/projects", json={"name": "denied", "repository": url})
        assert reply.status_code == 422 and "NOT-A-SECRET" not in reply.text
    reply = client.post(
        "/api/projects", json={"name": "denied", "repository": str(repository), "password": "NOT-A-SECRET"}
    )
    assert reply.status_code == 422 and "NOT-A-SECRET" not in reply.text
    assert client.get("/api/projects").json() == []


@pytest.mark.parametrize(
    "url",
    [
        "https://user:NOT-A-SECRET@outside.invalid/x.git",
        "http://public.invalid/x.git",
        "https://test.invalid/../private.git",
    ],
)
def test_server_registry_validates_urls_before_display(client, settings, url):
    private_json(settings.data / "sources.json", {"demo": {"url": url, "credential": "my-secret-key"}})
    reply = client.get("/api/repositories")
    assert reply.status_code == 422 and "NOT-A-SECRET" not in reply.text and "my-secret-key" not in reply.text


def test_private_git_registration_and_remote_sync(client, settings, forge):  # noqa: F811
    account = forge.provision("team" + uuid4().hex[:10])
    url = forge.source(settings.data, account, "sample")
    marker = account["password"]
    listing = client.get("/api/repositories")
    assert listing.json() == [{"alias": "team", "url": url}]
    data = {
        "name": "Private project",
        "repository": url,
        "base_branch": "main",
        "checks": [["python3", "-V"]],
    }
    reply = client.post("/api/projects", json=data)
    assert reply.status_code == 201, reply.text
    assert marker not in reply.text
    project = reply.json()
    path = "/api/projects/" + project["id"]
    with TestClient(create_app(settings)) as fresh:
        fresh.cookies.update(client.cookies)
        assert fresh.get(path).json() == project
    mirror = settings.data / "projects" / project["id"] / "repository.git"
    assert git(mirror, "remote", "get-url", "origin") == url
    assert marker not in (mirror / "config").read_text()
    base = client.get(path + "/source").json()["source_sha"]
    assert base == git(mirror, "rev-parse", "main")
    with forge.client(account) as remote:
        response = remote.post(
            f"/repos/{account['username']}/sample/contents/sync.txt",
            json={
                "message": "New upstream commit",
                "content": base64.b64encode(b"incoming").decode(),
                "branch": "main",
            },
        )
        response.raise_for_status()
        head = response.json()["commit"]["sha"]
    sync = client.post(
        path + "/sync", json={"base_sha": base, "source_sha": head, "idempotency_key": "private-remote-sync"}
    )
    assert sync.status_code == 202, sync.text
    worker = Runner(settings)
    try:
        worker.tick()
        for f in list(worker.futures):
            f.result(timeout=30)
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()
    row = client.get(path + "/attempts").json()[0]
    assert row["status"] == "review" and row["head_sha"] == head
    assert git(mirror, "rev-parse", "main") == base
    for endpoint in ("", "/attempts", "/events", "/source"):
        assert marker not in client.get(path + endpoint).text
    (settings.data / "secrets" / "source.json").unlink()
    assert client.get(path + "/source").status_code == 422
    assert client.post("/api/projects", json=data).status_code == 422
    private_json(settings.data / "sources.json", {"team": {"url": url + "-changed", "credential": "changed"}})
    assert client.get(path + "/source").status_code == 422
    assert len(client.get("/api/projects").json()) == 1
