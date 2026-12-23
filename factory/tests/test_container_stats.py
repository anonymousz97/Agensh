import pytest

from agensh_factory.domain import Rejected


@pytest.mark.parametrize("raw,value", [("88MiB", 88 * 1024**2), ("0.5GiB", 2**29), ("128kB", 128000)])
def test_parse_docker_units_without_estimation(raw, value):
    from agensh_factory.container_stats import metrics

    assert metrics({"MemUsage": raw + " / 768MiB", "CPUPerc": "7.4%"}) == {
        "cpu_percent": 7.4,
        "memory_bytes": value,
        "source": "docker stats",
    }
    for invalid in ("-1MiB", "???", "nan", "1"):
        with pytest.raises(ValueError):
            metrics({"MemUsage": invalid, "CPUPerc": "0%"})


def test_docker_denied_keeps_scoped_unknown_and_no_stats(client, project, settings, monkeypatch):
    import time

    from test_runs import create_run

    from agensh_factory import container_stats
    from agensh_factory.db import connect
    from agensh_factory.models import Control, Run

    engine, sessions = connect(settings.database_url)
    run = create_run(client, project)
    other = create_run(client, project)
    with sessions.begin() as db:
        row = db.get(Run, run["id"])
        row.state = "running"
        row.delivery = "gitea"
        db.get(Control, 1).runner_heartbeat = time.time()

    def denied(_):
        raise Rejected("denied")

    monkeypatch.setattr(container_stats, "container", denied)
    container_stats.observe(sessions)
    url = f"/api/projects/{project['id']}/capacity"
    item = client.get(url).json()["containers"]
    assert len(item) == 1 and item[0]["health"] == "unknown" and item[0]["resources"] is None
    assert client.get(url + "?run_id=" + other["id"]).json()["containers"] == []
    engine.dispose()
