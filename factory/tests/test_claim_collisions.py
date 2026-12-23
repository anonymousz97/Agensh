from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from conftest import task
from fastapi.testclient import TestClient
from test_auth import HEADERS, member


def test_two_operators_leave_one_claim_and_one_scoped_collision(client, project, repository):
    item = task(client, project)
    root = "/api/projects/" + project["id"]
    peer = member(client)
    client.put(root + "/members/alice", json={"role": "operator"}).raise_for_status()
    credentials = {"operator": client.cookies, "alice": peer.cookies}
    gate = Barrier(2)

    def send(username, simultaneous=True):
        with TestClient(client.app, headers=HEADERS) as caller:
            caller.cookies.update(credentials[username])
            if simultaneous:
                gate.wait(timeout=5)
            response = caller.post(
                root + "/tasks/" + item["id"] + "/dispatch",
                json={"version": 1, "runtime": "checks", "idempotency_key": "PRIVATE-" + username},
            )
            return username, response

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(send, credentials))
    ((winner, accepted), (loser, rejected)) = sorted(responses, key=lambda entry: entry[1].status_code)
    assert accepted.status_code == 202 and rejected.status_code == 409
    assert send(loser, False)[1].status_code == 409
    assert send(winner, False)[1].status_code == 202
    path = root + "/conflicts/claims"
    response = peer.get(path)
    assert response.status_code == 200 and "PRIVATE-" not in response.text
    [entry] = response.json()["items"]
    assert entry["owner"] == winner and entry["actor"] == loser
    assert entry["attempt_id"] == accepted.json()["id"] and entry["status"] == "queued"
    assert entry["task_id"] == item["id"] and entry["active"]
    assert len(client.get(root + "/attempts").json()) == 1
    assert client.get(root + "/conflicts").json() == []
    other = client.post("/api/projects", json={"name": "A", "repository": str(repository)}).json()
    outside = path.replace(project["id"], other["id"])
    assert peer.get(outside).status_code == 403
    assert client.get(outside).json()["items"] == []
    client.post(root + "/attempts/" + entry["attempt_id"] + "/cancel", json={}).raise_for_status()
    from agensh_factory.runner import Runner

    runner = Runner(client.app.state.settings)
    try:
        runner.tick()
    finally:
        runner.pool.shutdown()
        runner.engine.dispose()
    [history] = client.get(path).json()["items"]
    assert history["status"] == "cancelled" and not history["active"]
