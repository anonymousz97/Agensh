"""Run a single disposable two-repository cycle in the regular test suite."""

from endurance import exercise


def test_replay_does_not_execute_twice_after_restart():
    result = exercise(seconds=0, interval=0, restart_every=1)
    assert result["projects"] == result["runs"] == 2
    assert result["cycles"] == 1
    assert result["accepted"] == result["generations"] == 2
    assert result["replays"] == 4
    assert result["restarts"] == 1
    assert result["model_tokens"] == 0
