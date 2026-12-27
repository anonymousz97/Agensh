"""Hold queued work on provider evidence. No token reservation, model switch or command replay."""

import re

from . import antigravity
from .assignment import options
from .domain import audit, worker_harness
from .models import WorkerSnapshot
from .repairs import AGENTS


def antigravity_limit(entries, model):
    # agy reports group labels rather than stable model IDs. Only use an exact ID
    # or a recognized family. A different model's exhausted quota is irrelevant.
    family = re.match(r"^(gemini|claude|gpt)(?:\b|_)", model.casefold())
    labels = {
        "gemini": {"gemini models"},
        "claude": {"claude and gpt models", "claude models"},
        "gpt": {"claude and gpt models", "gpt models"},
    }
    groups = labels[family[1]] if family else set()
    matches = [q for q in entries if q["group"] == model or q["group"].casefold() in groups]
    exhausted = [q for q in matches if q.get("remaining") == 0]
    if exhausted:
        return False, max((q["reset_at"] for q in exhausted if q.get("reset_at")), default=None)
    return (True if matches and all(q.get("remaining", 0) > 0 for q in matches) else None), None


def hold(db, row, run):
    if not run or not run.auto_recover or row.runtime not in AGENTS:
        return None
    previous = row.waiting or {}
    model = options(row, run)["model"]
    if row.runtime == "antigravity":
        sample = antigravity.catalog(db)
        if sample["status"] != "ready":
            return previous or {"reason": "harness_unavailable"}
        profile = next((p for p in sample["profiles"] if p["name"] == run.mgy_profile), None)
        present = bool(profile and any(m["id"] == model for m in profile["models"]))
        allowed, reset = (
            antigravity_limit(profile.get("quotas", []), model) if profile and model else (None, None)
        )
    else:
        if worker_harness(db)[1] is not True:
            return (
                previous
                if previous.get("reason") in ("quota_exhausted", "model_unavailable")
                else {"reason": "harness_unavailable"}
            )
        samples = db.get(WorkerSnapshot, 3).samples
        if "quota" not in samples:
            return previous or {"reason": "provider_check"}
        quota = samples["quota"]
        allowed, reset = quota.get("allowed"), quota.get("reset_at")
        models = samples.get("models")
        present = (not model or any(m["id"] == model for m in models)) if models else None
    # A stale, missing or partial observation cannot erase a confirmed hold.
    missing = present is False or (present is None and previous.get("model_missing"))
    if allowed is False or (allowed is None and previous.get("reason") == "quota_exhausted"):
        return {
            "reason": "quota_exhausted",
            "reset_at": reset if allowed is False else previous.get("reset_at"),
            "model_missing": bool(missing),
        }
    if missing:
        return {"reason": "model_unavailable", "model_missing": True}
    return None


def observe(db, row, waiting):
    if row.waiting == waiting:
        return
    old = (row.waiting or {}).get("reason")
    row.waiting = waiting
    if waiting and waiting["reason"] != old:
        audit(db, row.project_id, "attempt.waiting", "runner", waiting, row.id)
    elif old and not waiting:
        audit(db, row.project_id, "attempt.resumed", "runner", {"reason": old}, row.id)
