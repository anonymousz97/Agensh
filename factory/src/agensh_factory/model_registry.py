"""Small, bounded worker observations. Never return raw app-server replies or credentials."""

import json
import os
import selectors
import subprocess
import time
from decimal import Decimal

from pydantic import TypeAdapter
from sqlalchemy import select

from .agents import Effort, ModelId, check_effort
from .domain import worker_harness
from .models import Price, WorkerSnapshot

MODEL = TypeAdapter(ModelId)
EFFORT = TypeAdapter(Effort)


def summarize(item):
    model = MODEL.validate_python(item["model"])
    efforts = [EFFORT.validate_python(row["reasoningEffort"]) for row in item["supportedReasoningEfforts"]]
    name = item.get("displayName")
    return dict(
        id=model,
        name=name if isinstance(name, str) and name.isprintable() and len(name) <= 120 else model,
        default=item.get("isDefault") is True,
        efforts=efforts[:32],
        default_effort=EFFORT.validate_python(item["defaultReasoningEffort"]),
    )


def quota_snapshot(reply):
    """Keep explicit permission only. Percentages and timestamps are never proof of recovery."""
    unknown = {"allowed": None, "reset_at": None}
    if not isinstance(reply, dict):
        return unknown
    allowed = reply.get("ordinaryUsageAllowed")
    if type(allowed) is not bool:
        allowed = None
    buckets = reply.get("rateLimitsByLimitId")
    bucket = buckets.get("codex") if isinstance(buckets, dict) else reply.get("rateLimits")
    if not isinstance(bucket, dict) or bucket.get("limitId") not in (None, "codex"):
        bucket = {}
    if bucket.get("spendControlReached") is True or bucket.get("rateLimitReachedType"):
        allowed = False
    resets = []
    if allowed is False:
        for key in ("primary", "secondary", "individualLimit"):
            window = bucket.get(key)
            if not isinstance(window, dict):
                continue
            used, reset = window.get("usedPercent"), window.get("resetsAt")
            full = type(used) is int and used == 100
            remaining = window.get("remainingPercent")
            if (
                (full or (type(remaining) is int and remaining == 0))
                and type(reset) is int
                and 0 < reset < 2**34
            ):
                resets.append(reset)
    return {"allowed": allowed, "reset_at": max(resets, default=None)}


def list_models(process, quota=None):
    deadline = time.monotonic() + 12
    pending = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)

        def request(identifier, method, params):
            message = {"method": method, "params": params}
            if identifier is not None:
                message["id"] = identifier
            process.stdin.write(json.dumps(message).encode() + b"\n")
            process.stdin.flush()
            if identifier is None:
                return
            while time.monotonic() < deadline:
                if b"\n" not in pending:
                    if not selector.select(max(0, deadline - time.monotonic())):
                        break
                    data = os.read(process.stdout.fileno(), 65536)
                    if not data or len(pending) + len(data) > 2**21:
                        raise ValueError("Invalid model list")
                    pending.extend(data)
                    continue
                line, _, rest = pending.partition(b"\n")
                pending[:] = rest
                reply = json.loads(line)
                if reply.get("id") == identifier and "method" not in reply:
                    return reply["result"]
            raise TimeoutError("Model list timed out")

        request(1, "initialize", {"clientInfo": {"name": "agensh_factory", "version": "1.0"}})
        request(None, "initialized", {})
        cursor = None
        models = {}
        for page in range(5):
            result = request(2 + page, "model/list", {"cursor": cursor, "limit": 100})
            for item in result["data"]:
                if not item.get("hidden"):
                    model = summarize(item)
                    models[model["id"]] = model
            cursor = result.get("nextCursor")
            if not cursor and len(models) <= 500:
                if quota is not None:
                    # Older and API-key clients may not support account limits.
                    # A failure must not erase a successfully read model catalog.
                    try:
                        quota.update(quota_snapshot(request(7, "account/rateLimits/read", {})))
                    except (KeyError, TypeError, ValueError, AttributeError, OSError):
                        quota.update(quota_snapshot(None))
                return list(models.values())
        raise ValueError("Incomplete catalog")


def discover(binary, *, quota=None):
    try:
        with subprocess.Popen(
            [binary, "app-server", "--listen", "stdio://", "--strict-config"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={k: v for k, v in os.environ.items() if not k.startswith(("FACTORY_", "GIT_"))},
        ) as process:
            try:
                return list_models(process, quota)
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
    except (KeyError, TypeError, ValueError, AttributeError, OSError, subprocess.SubprocessError):
        # A catalog probe must not mark an otherwise usable, logged-in CLI unavailable.
        return None


def observation(db):
    snapshot = db.get(WorkerSnapshot, 3)
    online, available, version = worker_harness(db)
    models = snapshot.samples.get("models") if snapshot else None
    if not online:
        status = "offline"
    elif available is None:
        status = "stale" if snapshot else "unknown"
    elif not available:
        status = "unavailable"
    else:
        status = "ready" if models else "unknown"
    return dict(
        provider="codex",
        status=status,
        version=version,
        observed_at=snapshot.observed_at if snapshot else None,
        models=models if status == "ready" else [],
    )


def validate_choices(db, *choices):
    pairs = [(c.model, c.effort) for c in choices if c and c.model and c.effort]
    if pairs:
        models = {m["id"]: m for m in observation(db)["models"]}
        for model, effort in pairs:
            check_effort(models.get(model), effort)


def registry(db):
    result = observation(db)
    by_id = {m["id"]: {**m, "price": None} for m in result["models"]}
    if by_id:
        prices = db.scalars(
            select(Price)
            .where(Price.provider == "codex", Price.model.in_(by_id), Price.effective_at <= time.time())
            .order_by(Price.effective_at.desc())
        )
        for price in prices:
            target = by_id.get(price.model)
            if target and not target["price"] and price.provider == "codex":
                rates = {
                    name: str(Decimal(getattr(price, name + "_micros")) / 1_000_000)
                    for name in ("input", "read", "write", "output")
                }
                target["price"] = dict(currency=price.currency, version=price.version, **rates)
    result["models"] = list(by_id.values())
    return result
