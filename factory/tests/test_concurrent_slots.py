"""Exercise four real concurrent check processes without consuming a model quota."""

import time
from dataclasses import replace

import pytest
from conftest import dispatch, task
from test_budget_admission import root
from test_capacity import capacity
from test_runs import drain
from test_scheduler import create_other, statuses

from agensh_factory.runner import Runner


@pytest.fixture
def settings(settings):
    return replace(settings, max_workers=4, timeout=40)


def test_four_slots_across_two_projects_with_queued_followers(client, project, settings):
    projects = [project, create_other(client, project)]
    gate = settings.data / "barrier"
    gate.mkdir()
    release = gate / "release"
    program = f"""from pathlib import Path
import time
directory = Path({str(gate)!r})
(directory / Path.cwd().parent.name).touch()
while not (directory / 'release').exists():
    time.sleep(0.05)
assert Path('README.md').read_text() == 'baseline\\n'
"""
    ids = {}
    for scope in projects:
        client.put(root(scope) + "/checks", json={"checks": [["python3", "-c", program]]}).raise_for_status()
        ids[scope["id"]] = [
            dispatch(client, scope, task(client, scope)).raise_for_status().json()["id"] for _ in range(3)
        ]
    worker = Runner(settings)
    try:
        for _ in range(5):
            worker.tick()
        limit = time.monotonic() + 12
        expected = {key for queue in ids.values() for key in queue[:2]}
        while time.monotonic() < limit and len(list(gate.iterdir())) < 4:
            time.sleep(0.05)
        assert {path.name for path in gate.iterdir()} == expected
        worker.tick()
        slots = []
        for scope in projects:
            report = capacity(client, scope)
            first, second, queued = ids[scope["id"]]
            assert report["host_limit"] == 4 and report["project_active"] == 2
            assert report["counts"]["running"] == 2 and report["counts"]["queued"] == 1
            assert report["waiting"] == [{"id": queued, "reason": "host_capacity"}]
            assert {slot["id"] for slot in report["slots"]} == {first, second}
            slots.extend(report["slots"])
        assert {slot["number"] for slot in slots} == {1, 2, 3, 4}
        assert len({slot["generation"] for slot in slots}) == 4
        assert all(slot["health"] == "active" for slot in slots)
        release.touch()
        drain(worker)
        worker.tick()
        worker.tick()
        drain(worker)
        for scope in projects:
            report = capacity(client, scope)
            assert report["slots"] == [] and report["waiting"] == []
            assert statuses(client, scope) == {key: "review" for key in ids[scope["id"]]}
            assert report["counts"]["generations"] == 3
        assert {path.name for path in gate.iterdir()} == {
            release.name,
            *ids[project["id"]],
            *ids[projects[1]["id"]],
        }
    finally:
        release.touch()
        worker.pool.shutdown()
        worker.engine.dispose()
