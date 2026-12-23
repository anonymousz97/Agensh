from conftest import dispatch, task
from sqlalchemy import select
from test_auth import member
from test_budget_admission import root
from test_runs import drain

from agensh_factory.models import Attempt, Event
from agensh_factory.runner import Runner


def test_retry_new_generation_scoped_once_per_command_and_version(client, project, settings):
    item = task(client, project)
    a = dispatch(client, project, item).json()
    path = root(project) + "/attempts/" + a["id"]
    worker = Runner(settings)
    try:
        assert client.get(path).json()["command"]["retry_version"] is None
        client.post(path + "/cancel")
        worker.tick()
        version = client.get(path).json()["command"]["retry_version"]
        assert version == item["version"] + 2
        body = {"version": version, "idempotency_key": "retry-unique-1"}
        peer = member(client)
        assert peer.post(path + "/retry", json=body).status_code == 403
        client.put(root(project) + "/members/alice", json={"role": "viewer"})
        assert peer.get(path).json()["command"]["retry_version"] is None
        assert peer.post(path + "/retry", json=body).status_code == 403
        client.put(root(project) + "/members/alice", json={"role": "operator"})
        assert peer.post(path + "/retry", json={**body, "version": version + 1}).status_code == 409
        created = peer.post(path + "/retry", json=body)
        assert created.status_code == 202, created.text
        successor = created.json()
        assert successor["status"] == "queued" and successor["id"] != a["id"]
        assert peer.post(path + "/retry", json=body).json()["id"] == successor["id"]
        assert client.post(path + "/retry", json=body).status_code == 409
        assert client.get(path).json()["command"]["retry_version"] is None
        assert (
            peer.post(path + "/retry", json={**body, "idempotency_key": "other-unique-2"}).status_code == 409
        )
        worker.tick()
        drain(worker)
        with worker.sessions() as db:
            assert db.get(Attempt, successor["id"]).status == "review"
            assert db.get(Attempt, a["id"]).status == "cancelled"
            [audit] = list(db.scalars(select(Event).where(Event.kind == "attempt.retried")))
            assert audit.actor == "alice" and audit.detail["previous_id"] == a["id"]
    finally:
        worker.pool.shutdown()
        worker.engine.dispose()
