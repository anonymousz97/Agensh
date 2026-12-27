"""Run a single disposable two-repository cycle in the regular test suite."""

import pytest
from endurance import exercise


def test_replay_does_not_execute_twice_after_restart():
    result = exercise(seconds=0, interval=0, restart_every=1)
    assert result["projects"] == result["runs"] == 2
    assert result["cycles"] == 1
    assert result["accepted"] == result["generations"] == 2
    assert result["replays"] == 4
    assert result["restarts"] == 1
    assert result["model_tokens"] == 0
    assert result["database"] == "sqlite"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "sqlite:///factory_test",
        "mysql+pymysql://localhost/main",
        "mysql+pymysql://localhost/main?db=factory_test",
    ],
)
def test_mysql_endurance_only_takes_an_explicit_disposable_database(monkeypatch, url):
    monkeypatch.setenv("FACTORY_DATABASE_URL", "mysql+pymysql://localhost/production")
    monkeypatch.setenv("FACTORY_TEST_MYSQL_URL", url)
    with pytest.raises(ValueError, match="factory_test"):
        exercise(seconds=0, interval=0, restart_every=1, mysql=True)


def test_mysql_endurance_never_resets_a_busy_or_populated_schema(settings):
    if settings.database_url.startswith("sqlite:"):
        pytest.skip("Uses the MySQL test schema lock")
    # The fixture owns the advisory lock and contains tables. The standalone
    # script must refuse to migrate, drop or write into that database.
    with pytest.raises(RuntimeError, match="exclusive|empty"):
        exercise(seconds=0, interval=0, restart_every=1, mysql=True)
