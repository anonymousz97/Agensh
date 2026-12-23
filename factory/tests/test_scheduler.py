from concurrent.futures import ThreadPoolExecutor

from conftest import dispatch, task
from test_budget_admission import root, set_limit, workers  # noqa: F401

from agensh_factory.models import Attempt


def create_other(client, project):
    response = client.post(
        "/api/projects",
        json={"name": "other", "repository": project["repository"], "checks": project["checks"]},
    )
    assert response.status_code == 201
    return response.json()


def statuses(client, project):
    return {r["id"]: r["status"] for r in client.get(root(project) + "/attempts").json()}


def test_worker_race_respects_project_limits_and_does_not_starve_other_projects(client, project, workers):  # noqa: F811
    other = create_other(client, project)
    assert set_limit(client, project, max_workers=1).status_code == 200
    first, second = [dispatch(client, project, task(client, project)).json() for _ in range(2)]
    third = dispatch(client, other, task(client, other)).json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda worker: worker.tick(), workers))
    assert statuses(client, project) == {first["id"]: "running", second["id"]: "queued"}
    assert statuses(client, other) == {third["id"]: "running"}
    with workers[0].sessions.begin() as db:
        workers[0].finish(db, db.get(Attempt, third["id"]), "review")
    workers[1].tick()
    assert statuses(client, project)[second["id"]] == "queued"
    with workers[0].sessions.begin() as db:
        workers[0].finish(db, db.get(Attempt, first["id"]), "review")
    workers[0].tick()
    assert statuses(client, project)[second["id"]] == "running"


def test_fair_turns_even_with_priority_and_aged_queue(client, project, workers):  # noqa: F811
    other = create_other(client, project)
    low = dispatch(client, project, task(client, project, priority="low")).json()
    urgent = dispatch(client, project, task(client, project, priority="urgent")).json()
    next_project = dispatch(client, other, task(client, other)).json()
    workers[0].tick()
    assert statuses(client, project)[urgent["id"]] == "running"
    workers[1].tick()
    assert statuses(client, other)[next_project["id"]] == "running"
    with workers[1].sessions.begin() as db:
        db.get(Attempt, low["id"]).created_at -= 3600
        workers[1].finish(db, db.get(Attempt, urgent["id"]), "failed")
    new = dispatch(client, project, task(client, project, priority="urgent")).json()
    workers[1].tick()
    assert (
        statuses(client, project)[low["id"]] == "running" and statuses(client, project)[new["id"]] == "queued"
    )


def test_exhausted_project_does_not_block_a_neighbour(client, project, workers):  # noqa: F811
    from agensh_factory.telemetry import record

    other = create_other(client, project)
    set_limit(client, project)
    queued = dispatch(client, project, task(client, project)).json()
    later = dispatch(client, other, task(client, other)).json()
    with workers[0].sessions.begin() as db:
        record(db, project["id"], "debit", {"usage": {"input_tokens": 1000, "output_tokens": 1}})
    workers[0].tick()
    assert statuses(client, project)[queued["id"]] == "queued"
    assert statuses(client, other)[later["id"]] == "running"
