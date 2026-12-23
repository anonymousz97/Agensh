"""Worker-only Docker observations, independent of API requests and dispatch heartbeats."""

import json
import re
import time
from decimal import Decimal

import httpx
from sqlalchemy import select

from .domain import Rejected
from .models import Run, WorkerSnapshot
from .stack import container, docker, endpoint

UNITS = {"B": 1, "kB": 1000, "MB": 1000**2, "GB": 1000**3, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3}


def metrics(item):
    usage = item["MemUsage"].partition("/")[0].strip()
    value = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([A-Za-z]+)", usage)
    cpu = re.fullmatch(r"(\d+(?:\.\d+)?)%", item["CPUPerc"])
    if not cpu or not value or value[2] not in UNITS:
        raise ValueError("Unavailable container measurement")
    return dict(
        source="docker stats",
        cpu_percent=float(cpu[1]),
        memory_bytes=int(Decimal(value[1]) * UNITS[value[2]]),
    )


def active(selection=Run):
    return select(selection).where(
        Run.delivery == "gitea", Run.state.in_(["running", "blocked", "pausing", "paused"])
    )


def observe(sessions):
    with sessions() as db:
        runs = list(db.scalars(active()))
    if not runs:
        return
    samples = {}
    targets = {}
    with httpx.Client(timeout=2, trust_env=False) as client:
        for run in runs:
            sample = dict(project_id=run.project_id, health="unknown", resources=None)
            samples[run.id] = sample
            try:
                key = container(run)
                if not key:
                    sample["health"] = "missing"
                    continue
                targets[key] = sample
                response = client.get(endpoint(key) + "/api/healthz")
                sample["health"] = (
                    "healthy"
                    if response.is_success and response.json().get("status") == "pass"
                    else "unhealthy"
                )
            except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                continue
    if targets:
        try:
            lines = docker("stats", "--no-stream", "--format", "{{json .}}", *targets.keys(), timeout=10)
        except Rejected:
            lines = ""
        for line in lines.splitlines():
            try:
                item = json.loads(line)
                sample = targets[item["ID"]]
                sample["resources"] = metrics(item)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    with sessions.begin() as db:
        db.merge(WorkerSnapshot(id=2, observed_at=time.time(), samples=samples))


def report(db, project_id, run_id, online, now):
    query = active(Run.id).where(Run.project_id == project_id)
    if run_id:
        query = query.where(Run.id == run_id)
    snapshot = db.get(WorkerSnapshot, 2)
    available = online and snapshot and 0 <= now - snapshot.observed_at < 30
    results = []
    for identifier in db.scalars(query.order_by(Run.created_at.desc()).limit(100)):
        sample = snapshot.samples.get(identifier) if available else None
        if not sample or sample["project_id"] != project_id:
            sample = None
        results.append(
            dict(
                run_id=identifier,
                service="Gitea",
                health=sample["health"] if sample else "unknown",
                resources=sample["resources"] if sample else None,
                sampled_at=snapshot.observed_at if sample else None,
            )
        )
    return results
