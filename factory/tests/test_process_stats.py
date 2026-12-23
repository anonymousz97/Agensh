import os
import subprocess
from unittest.mock import patch

import pytest

from agensh_factory.process_stats import sample_groups


def test_single_numeric_snapshot_filters_and_sums_groups():
    rows = "  41  88.5 20\n42 0.0 0\n99 90.2 100\n41  25.0  12\n"
    with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, rows)) as run:
        samples = sample_groups({"first": 41, "idle": 42, "gone": 43, "invalid": "99"})

    run.assert_called_once()
    args, options = run.call_args
    assert args[0] == ["ps", "-A", "-o", "pgid=", "-o", "pcpu=", "-o", "rss="]
    assert options["env"]["LC_ALL"] == "C"
    assert options["stderr"] == subprocess.DEVNULL
    assert 0 < options["timeout"] <= 5
    assert samples == {
        "first": {"source": "ps", "cpu_percent": 113.5, "rss_bytes": 32 * 1024, "processes": 2},
        "idle": {"source": "ps", "cpu_percent": 0.0, "rss_bytes": 0, "processes": 1},
    }


def test_malformed_rows_do_not_create_samples():
    rows = """bad 2 3
7 2
7 -1 3
7 nan 3
7 inf 3
7 2 -3
7 2 1.5
7 2 3 extra
8 1.5 4
"""
    rows += "7 " + "9" * 400 + " 3\n"
    with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, rows)):
        assert sample_groups({"bad": 7, "ok": 8}) == {
            "ok": {"source": "ps", "cpu_percent": 1.5, "rss_bytes": 4096, "processes": 1}
        }


@pytest.mark.parametrize(
    "failure", [PermissionError(), FileNotFoundError(), subprocess.TimeoutExpired("ps", 2)]
)
def test_unavailable_ps(failure):
    with patch("subprocess.run", side_effect=failure):
        assert sample_groups({"attempt": 7}) == {}


def test_failed_ps_discards_partial_output():
    with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, "7 2 3", "private")):
        assert sample_groups({"attempt": 7}) == {}


def test_no_subprocess_without_valid_groups():
    with patch("subprocess.run") as run:
        assert sample_groups({}) == {}
        assert sample_groups({"zero": 0, "negative": -1, "bool": True, "float": 1.0}) == {}
    run.assert_not_called()


@pytest.mark.skipif(os.name != "posix", reason="Requires POSIX process groups")
def test_real_group_disappears_after_exit():
    try:
        subprocess.run(
            ["ps", "-A", "-o", "pgid="],
            env={"LC_ALL": "C"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        pytest.skip("Process listing unavailable")

    with subprocess.Popen(["sleep", "10"], start_new_session=True) as worker:
        groups = {"worker": worker.pid}
        try:
            sample = sample_groups(groups)["worker"]
            assert sample["processes"] == 1
            assert sample["cpu_percent"] >= 0
            assert sample["rss_bytes"] > 0
        finally:
            worker.terminate()
    assert sample_groups(groups) == {}
