"""Read worker process-group usage without collecting command lines."""

import math
import re
import subprocess


def sample_groups(groups: dict[str, int]) -> dict[str, dict]:
    """Return only attempts with observable processes in a single ps snapshot."""
    valid = {key: pgid for key, pgid in groups.items() if type(pgid) is int and pgid > 0}
    if not valid:
        return {}

    try:
        result = subprocess.run(
            ["ps", "-A", "-o", "pgid=", "-o", "pcpu=", "-o", "rss="],
            env={"LC_ALL": "C"},
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="ascii",
            errors="replace",
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if result.returncode:
        return {}

    selected = set(valid.values())
    totals = {}
    for line in result.stdout.splitlines():
        row = re.fullmatch(r"\s*(\d+)\s+(\d+(?:\.\d+)?)\s+(\d+)\s*", line, re.ASCII)
        if not row:
            continue
        try:
            pgid = int(row[1])
            if pgid not in selected:
                continue
            cpu, rss, count = totals.get(pgid, (0.0, 0, 0))
            cpu += float(row[2])
            if math.isfinite(cpu):
                totals[pgid] = cpu, rss + int(row[3]) * 1024, count + 1
        except ValueError:
            continue

    samples = {}
    for key, pgid in valid.items():
        if pgid in totals:
            cpu, rss, count = totals[pgid]
            samples[key] = {"source": "ps", "cpu_percent": cpu, "rss_bytes": rss, "processes": count}
    return samples
