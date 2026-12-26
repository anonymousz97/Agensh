"""Evidence is indexed under the assignment lock. No filesystem access on HTTP reads."""

import hashlib
import os
import re

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from .models import Artifact, Attempt, Delivery, SessionTrace

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_SECRET = re.compile(
    r"""(?ix)authorization\s*:|(?:bearer|basic)\s+\S+|(?:api[-_ ]?key|token|password|passwd|secret|cookie|credentials?|private[-_ ]?key|access[-_ ]?key|signature)["']?\s*[:=]"""
    r"|(?:https?|ssh|ftp|mysql|postgres(?:ql)?)(?:\+\w+)?://[^/\s]+@"
    r"|\b(?:sk-[a-z0-9_-]{10,}|gh[pousr]_[a-z0-9_]{12,}|github_pat_[a-z0-9_]+|AKIA[A-Z0-9]{16}|eyJ[\w-]{10,}\.[\w-]+\.)"
    r"|--(?:password|token|secret|api-key)\b"
)


def excerpt(value, limit=4000):
    """Withhold suspect lines before clipping, including multiline private keys."""
    text = _ANSI.sub("", str(value)).replace("\x00", "")
    if len(text) > 1024 * 1024:
        return "[redacted]"
    text = re.sub(
        r"(?s)-----BEGIN [^\n]*?PRIVATE KEY-----.*?(?:-----END [^\n]*?PRIVATE KEY-----|\Z)",
        "[redacted]",
        text,
    )
    if "PRIVATE KEY-----" in text:
        return "[redacted]"
    safe = "\n".join("[redacted]" if _SECRET.search(line) else line for line in text.splitlines())
    return safe[-limit:].encode("utf-8", "replace").decode()


def agent_excerpt(value, planning=False):
    # Neither a proposal nor a tester verdict can be parsed from a truncated suffix.
    if planning:
        return excerpt(value, 16000) if len(value) <= 16000 else "[oversized proposal]"
    return excerpt(value)


def _records(db, row):
    return {
        (item.kind, item.position): item
        for item in db.scalars(select(Artifact).where(Artifact.attempt_id == row.id))
    }


def _sets(db, row):
    ticket = db.get(Delivery, row.id)
    yield "head", row.head_sha, row.checks
    if ticket and ticket.project_id == row.project_id and ticket.run_id == row.run_id:
        yield "base", ticket.base_sha, ticket.base_checks


def index(db, row, agent_text=None):
    records = _records(db, row)
    additions = []

    def capture(kind, position, sha, value):
        if (kind, position) in records or not isinstance(value, str):
            return
        structured = (row.agent_profile or {}).get("planning") or (row.flow or {}).get("kind") == "qa"
        text = agent_excerpt(value, kind == "agent" and structured)
        raw = text.encode()
        additions.append(
            Artifact(
                attempt_id=row.id,
                kind=kind,
                position=position,
                head_sha=sha,
                text=text,
                digest=hashlib.sha256(raw).hexdigest(),
                size=len(raw),
            )
        )

    for kind, _, checks in _sets(db, row):
        for i, check in enumerate(checks):
            capture(kind, i, check.get("head_sha"), check.get("output"))
        # Avoid a second readable copy that could outlive evidence retention.
        if any("output" in c for c in checks):
            stripped = [{k: v for k, v in c.items() if k != "output"} for c in checks]
            if kind == "head":
                row.checks = stripped
            else:
                db.get(Delivery, row.id).base_checks = stripped
    if agent_text:
        capture("agent", 0, None, agent_text)
    db.add_all(additions)
    db.flush()
    return len(additions)


def check_excerpt(path):
    from .acp_dispatch import read_file

    try:
        return compact_check_excerpt(read_file(path, 1024 * 1024).decode("utf-8", "replace"))
    except (OSError, ValueError):
        return None


_DIAGNOSTIC = re.compile(r"(?i)assert|error|fail|traceback|exception|mismatch|expected|^E\s|^[+-]\s")
_SECRET_ENV = re.compile(r"(?i)key|token|secret|password|passwd|credential|cookie|authorization")


def compact_check_excerpt(value, limit=4000):
    return compact_diagnostics(filter_check_output(value), limit)


def filter_check_output(value):
    # Replace known credentials even if the command printed them without a label.
    value = _ANSI.sub("", value).replace("\x00", "")
    for name, secret in os.environ.items():
        if len(secret) >= 8 and _SECRET_ENV.search(name):
            value = value.replace(secret, "[redacted]")
    return excerpt(value, 1024 * 1024)


def compact_diagnostics(safe, limit=4000):
    if len(safe) <= limit:
        return safe
    lines = safe.splitlines()
    diagnostics = list(dict.fromkeys(line for line in lines if _DIAGNOSTIC.search(line)))
    detail_limit = limit * 2 // 3
    if diagnostics:
        # Share the budget across the suite so long diffs near the start
        # cannot consume the space for later failures.
        count = min(len(diagnostics), max(1, detail_limit // 100))
        width = detail_limit // count - 1
        details = "\n".join(diagnostics[index * len(diagnostics) // count][:width] for index in range(count))
    else:
        details = safe[:detail_limit]
    return details + "\n[…excerpt…]\n" + safe[-(limit - len(details) - 20) :]


def backfill(sessions):
    """Upgrade historical excerpts in small batches, without reading any files."""
    cursor = ""
    added = 0
    while True:
        with sessions.begin() as db:
            rows = list(
                db.scalars(
                    select(Attempt)
                    .where(
                        Attempt.id > cursor,
                        Attempt.status.in_(("failed", "cancelled", "accepted", "rejected", "review")),
                    )
                    .order_by(Attempt.id)
                    .limit(50)
                    .with_for_update()
                )
            )
            if not rows:
                return added
            for row in rows:
                added += index(db, row)
                cursor = row.id


def _state(item):
    if not item:
        return "missing"
    if item.expired_at is not None:
        return "expired"
    if item.text is None:
        return "missing"
    raw = item.text.encode()
    if len(raw) != item.size or hashlib.sha256(raw).hexdigest() != item.digest:
        return "corrupt"
    return "available"


def _metadata(item):
    return dict(
        id=item.id if item else None,
        state=_state(item),
        digest=item.digest if item else None,
        captured_at=item.captured_at if item else None,
        size=item.size if item else None,
    )


def register_evidence(app, DB, USER):
    router = APIRouter(prefix="/api/projects/{project_id}/attempts/{attempt_id}", tags=["evidence"])

    def scoped(db, project_id, attempt_id):
        row = db.get(Attempt, attempt_id)
        if not row or row.project_id != project_id or row.id != attempt_id:
            raise HTTPException(404, "Unknown attempt")
        return row

    @router.get("/evidence")
    def evidence_manifest(project_id: str, attempt_id: str, db=DB, user=USER):
        row = scoped(db, project_id, attempt_id)
        records = _records(db, row)
        checks = []
        for kind, expected, results in _sets(db, row):
            for i, check in enumerate(results):
                item = records.get((kind, i))
                sha = check.get("head_sha")
                matches = expected and sha == expected and (not item or item.head_sha == sha)
                checks.append(
                    {
                        **_metadata(item),
                        "kind": kind,
                        "position": i,
                        "head_sha": sha,
                        "exit_code": check.get("exit_code"),
                        "source": check.get("source", "runner"),
                        "trust": "runner" if matches else "stale",
                    }
                )
        agent = records.get(("agent", 0))
        trace = db.get(SessionTrace, row.id)
        ticket = db.get(Delivery, row.id)
        return dict(
            attempt_id=row.id,
            checks=checks,
            agent={**_metadata(agent), "trust": "agent"}
            if agent or row.runtime in ("agensh", "codex", "antigravity")
            else None,
            base_sha=row.base_sha,
            head_sha=row.head_sha,
            pull=ticket.pull if ticket and ticket.project_id == project_id else None,
            archive={"events": trace.last_seq, "closed_at": trace.closed_at} if trace else None,
            can_read=db.info["role"] == "owner",
        )

    @router.get("/evidence/{artifact_id}")
    def evidence_content(project_id: str, attempt_id: str, artifact_id: str, db=DB, user=USER):
        row = scoped(db, project_id, attempt_id)
        if not re.fullmatch("[a-f0-9]{32}", artifact_id):
            raise HTTPException(404, "Unknown evidence")
        item = db.get(Artifact, artifact_id)
        if not item or item.attempt_id != row.id or item.kind not in ("agent", "head", "base"):
            raise HTTPException(404, "Unknown evidence")
        if _state(item) != "available":
            raise HTTPException(410, "Evidence unavailable")
        return {"text": item.text, **_metadata(item)}

    app.include_router(router)
