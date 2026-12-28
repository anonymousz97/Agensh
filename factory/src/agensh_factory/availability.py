"""Hold queued work on provider evidence. No token reservation, model switch or command replay."""

import hashlib
import re
import time

from sqlalchemy import or_, select

from . import antigravity
from .assignment import options
from .domain import audit, worker_harness
from .models import Run, WorkerSnapshot
from .repairs import AGENTS

CODEX = 3
ANTIGRAVITY = 4
# A restart discards all ready/available samples. Remember only explicit
# denials for active, opted-in runs until the same provider lifts them.
DENIALS = {CODEX: 5, ANTIGRAVITY: 6}


def matching(entries, model):
    # agy reports group labels rather than stable model IDs. Only use an exact ID
    # or a recognized family. A different model's exhausted quota is irrelevant.
    family = re.match(r"^(gemini|claude|gpt)(?:\b|_)", model.casefold())
    labels = {
        "gemini": {"gemini models"},
        "claude": {"claude and gpt models", "claude models"},
        "gpt": {"claude and gpt models", "gpt models"},
    }
    groups = labels[family[1]] if family else set()
    return [q for q in entries if q["group"] == model or q["group"].casefold() in groups]


def limits(entries, previous):
    """Missing windows do not prove that a previous denial has cleared."""
    denied = dict(previous)
    for entry in sorted(entries, key=lambda e: e.get("remaining", 0), reverse=True):
        key = entry["group"].casefold() + ":" + entry.get("window", "").casefold()
        if entry.get("remaining") == 0:
            denied[key] = entry.get("reset_at")
        elif entry.get("remaining", 0) > 0:
            denied.pop(key, None)
    return denied


def profile_key(profile):
    # Run IDs change. Never put account names into the durable denial history.
    return hashlib.sha256(profile.encode()).hexdigest()


def profile_denials(memory, profile, model):
    windows = memory.get("profiles", {}).get(profile_key(profile), {})
    # Antigravity LABEL excludes ':' in both group and window.
    groups = [{"group": key.split(":", 1)[0], "key": key} for key in windows]
    return {item["key"]: windows[item["key"]] for item in matching(groups, model.casefold())}


def publish(db, provider, samples):
    """Keep a denial even when the worker currently has no slot to inspect queued work."""
    now = time.time()
    db.merge(WorkerSnapshot(id=provider, observed_at=now, samples=samples))
    key = DENIALS[provider]
    previous = db.get(WorkerSnapshot, key)
    holds = {}
    active = select(Run.id, Run.model, Run.mgy_profile, Run.quota_pool_id).where(
        or_(Run.auto_recover.is_(True), Run.quota_pool_id.is_not(None)),
        Run.state.in_(("starting", "running", "pausing", "paused")),
        Run.runtime == "antigravity"
        if provider == ANTIGRAVITY
        else Run.runtime.in_(("codex", "agensh", "auto")),
    )
    profiles = {p["name"]: p for p in samples.get("profiles", [])}
    pooled = set()
    for run_id, model, profile, pool_id in db.execute(active):
        denied = previous.samples.get(run_id, {}) if previous else {}
        if provider == ANTIGRAVITY:
            if pool_id and profile:
                pooled.add(profile)
            entries = profiles.get(profile, {}).get("quotas", [])
            denied = limits(matching(entries, model), denied) if model else {}
        else:
            quota = samples.get("quota") or {}
            if quota.get("allowed") is False:
                denied = {"codex": quota.get("reset_at")}
            elif quota.get("allowed") is True:
                denied = {}
        if denied:
            holds[run_id] = denied
    if provider == ANTIGRAVITY:
        # A newly approved run using this same account cannot bypass a
        # previously denied window by presenting a partial, positive sample.
        shared = dict(previous.samples.get("profiles", {})) if previous else {}
        for name, profile in profiles.items():
            account = profile_key(name)
            if name in pooled or account in shared:
                denied = limits(profile.get("quotas", []), shared.get(account, {}))
                if denied:
                    shared[account] = denied
                else:
                    shared.pop(account, None)
        if shared:
            holds["profiles"] = shared
    if holds or previous:
        db.merge(WorkerSnapshot(id=key, observed_at=now, samples=holds))


def hold(db, row, run):
    if not run or not run.auto_recover or row.runtime not in AGENTS:
        return None
    previous = row.waiting or {}
    config = options(row, run)
    model = config["model"]
    provider = ANTIGRAVITY if row.runtime == "antigravity" else CODEX
    memory = db.get(WorkerSnapshot, DENIALS[provider])
    denied = memory.samples.get(run.id, {}) if memory else {}
    if row.runtime == "antigravity":
        sample = antigravity.catalog(db)
        if sample["status"] != "ready":
            return previous or {"reason": "harness_unavailable"}
        profile = next((p for p in sample["profiles"] if p["name"] == run.mgy_profile), None)
        present = bool(profile and any(m["id"] == model for m in profile["models"]))
        entries = matching(profile.get("quotas", []), model) if profile and model else []
        denied = limits(entries, denied)
        allowed = True if entries and all(q.get("remaining", 0) > 0 for q in entries) else None
        reset = None
    else:
        if worker_harness(db)[1] is not True:
            return (
                previous
                if previous.get("reason") in ("quota_exhausted", "model_unavailable")
                else {"reason": "harness_unavailable"}
            )
        samples = db.get(WorkerSnapshot, CODEX).samples
        if "quota" not in samples:
            return previous or {"reason": "provider_check"}
        quota = samples["quota"]
        allowed, reset = quota.get("allowed"), quota.get("reset_at")
        models = samples.get("models")
        effort = config["effort"]
        present = None
        if models:
            present = not model or any(
                m["id"] == model and (not effort or effort in m.get("efforts", [])) for m in models
            )
    if denied:
        allowed = False
        reset = max((v for v in denied.values() if v), default=None)
    # A stale, missing or partial observation cannot erase a confirmed hold.
    missing = present is False or (
        present is None and (previous.get("model_missing") or (row.agent_profile or {}).get("await_model"))
    )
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
