"""Optional, owner-only snapshots of public agent updates. Never read raw transcripts."""

import json
import os
import re
import shlex
import time
from collections import deque
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from .activity_io import MAX_BYTES, live, regular
from .evidence import excerpt
from .execution import private_json

_FILENAME = "activity.json"
_KEYS = ("project_id", "task_id", "attempt_id", "run_id", "generation")
_LIMIT = 64
_CHECK = re.compile(r"(check|base-check|baseline|setup|baseline-setup)-([0-9]{1,4})")
_RESTRICTED = re.compile(
    r"(?i)(?:\b(?:authorization|set-cookie|x-api-key|cookie|password|passphrase|token|secret)\b[\"']?\s*[:=]"
    r"|\b(?:sk-[\w-]{10,}|github_pat_|gh[pousr]_|xox[baprs]-)\S*|://[^/\s]+@|-----BEGIN .{0,40}PRIVATE KEY)"
)


class _Public(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Step(_Public):
    step: str = Field(min_length=1, max_length=300)
    status: Literal["pending", "inProgress", "completed", "proposed"]


Program = Literal[
    "make",
    "npm",
    "pnpm",
    "yarn",
    "python",
    "python3",
    "git",
    "rg",
    "ls",
    "find",
    "cat",
    "grep",
    "sed",
    "pytest",
    "tsc",
    "vitest",
    "jest",
    "cargo",
    "go",
    "ruff",
    "uv",
]
PROGRAMS = frozenset(get_args(Program))


class Update(_Public):
    seq: int = Field(gt=0)
    at: float = Field(gt=0, lt=253402300800)
    kind: Literal["message", "decision", "plan", "edit", "terminal"]
    program: Program | None = None
    text: str | None = Field(default=None, max_length=1500)
    plan: list[Step] | None = Field(default=None, max_length=24)
    status: Literal["completed", "failed", "declined", "unknown"] | None = None
    exit_code: int | None = Field(default=None, ge=-(2**31), lt=2**31)
    output: str | None = Field(default=None, max_length=3000)
    truncated: bool = False


def _clean(value, limit):
    if not isinstance(value, str):
        return None
    # Redact full records, never a tail cut in the middle of a credential.
    safe = excerpt(value, limit=MAX_BYTES)
    safe = "\n".join("[redacted]" if _RESTRICTED.search(line) else line for line in safe.split("\n"))
    return "".join(c for c in safe[-limit:] if c.isprintable() or c in "\n\t")


def _parts(command):
    if not isinstance(command, str) or len(command) > 4096:
        return []
    try:
        parts = shlex.split(command)
        if (
            len(parts) == 3
            and os.path.basename(parts[0]) in {"sh", "bash", "zsh"}
            and parts[1] in {"-lc", "-c"}
        ):
            command = parts[2]
            parts = shlex.split(command)
    except ValueError:
        return []
    if not parts or re.search(r"[;&|<>$()\x60\r\n]", command) or _RESTRICTED.search(command):
        return []
    if parts[:2] == ["uv", "run"]:
        parts = parts[2:]
        if parts[:1] == ["--project"]:
            parts = parts[2:]
    if parts[:1] in (["python"], ["python3"]) and parts[1:2] == ["-m"]:
        parts = parts[2:]
    return parts


def _validation(parts):
    """Only include output for recognizable build/test commands. Do not publish argv."""
    if not parts:
        return False
    exe = parts[0]
    if exe in {"npm", "pnpm", "yarn"}:
        args = parts[3:] if parts[1:2] == ["--prefix"] else parts[1:]
        if args[:1] == ["run"]:
            args = args[1:]
        return bool(args) and args[0] in {"build", "test", "test:e2e", "lint", "typecheck", "check"}
    if exe == "git":
        return parts[1:] == ["diff", "--check"]
    if exe == "make":
        return parts[1:] in (["check"], ["test"], ["build"])
    if exe == "ruff":
        return parts[1:2] == ["check"] or (parts[1:2] == ["format"] and "--check" in parts)
    return exe in {"pytest", "tsc", "vitest", "jest"} or parts[:2] in (["cargo", "test"], ["go", "test"])


def _project(item, done):
    kind = item.get("type")
    if kind == "todo_list":
        steps = [
            {"step": s["text"], "status": "completed" if s.get("completed") else "pending"}
            for s in item.get("items", [])[:24]
        ]
        return _plan(steps, None)
    if not done:
        return None
    if kind in ("agentMessage", "agent_message"):
        # Only complete public messages. Never combine arbitrary deltas or reasoning items.
        if item.get("phase") != "commentary" and not (kind == "agent_message" and item.get("phase") is None):
            return None
        text = _clean(item.get("text"), 1500)
        if not text:
            return None
        cut = len(item["text"]) > 1500
        if not cut and text.startswith("[PLAN]"):
            rows = [line.strip().lstrip("-• ").strip() for line in text[6:].splitlines() if line.strip()]
            if rows:
                return _plan([dict(step=line, status="proposed") for line in rows], None)
        if not cut and text.startswith("[DECISION]"):
            return dict(kind="decision", text=text[10:].strip())
        return dict(kind="message", text=text, truncated=cut)
    status = item.get("status")
    if status not in ("completed", "failed", "declined"):
        status = "unknown"
    if kind in ("fileChange", "file_change"):
        return dict(kind="edit", status=status)
    if kind in ("commandExecution", "command_execution"):
        raw = item.get("aggregatedOutput", item.get("aggregated_output"))
        parts = _parts(item.get("command"))
        output = _clean(raw, 3000) if _validation(parts) else None
        program = parts[0] if parts and parts[0] in PROGRAMS else None
        return dict(
            kind="terminal",
            program=program,
            status=status,
            exit_code=item.get("exitCode", item.get("exit_code")),
            output=output,
            truncated=output is not None and len(raw) > 3000,
        )
    return None


def _plan(steps, explanation):
    if not isinstance(steps, list):
        return None
    plan = [Step(step=_clean(i["step"], 300), status=i["status"]) for i in steps[:24]]
    return dict(kind="plan", plan=plan, text=_clean(explanation, 1500), truncated=len(steps) > 24)


class Recorder:
    """One in-memory, bounded journal per native session. Observations cannot authorize a delivery."""

    def __init__(self, directory, assignment):
        self.directory = directory
        self.scope = {k: assignment[k] for k in _KEYS}
        self.items = deque()
        self.sizes = deque()
        self.plan = None
        self.dirty = False
        self.seq = 0
        self.session = None

    def observe(self, native, method, payload, *, defer=False):
        if not native or self.session not in (None, native):
            return
        try:
            if method == "turn/plan/updated":
                fields = _plan(payload.get("plan"), payload.get("explanation"))
            elif method in ("item/completed", "item.completed", "item.started", "item.updated"):
                item = payload.get("item")
                if not isinstance(item, dict):
                    return
                fields = _project(item, method in ("item/completed", "item.completed"))
            else:
                return
            if not fields:
                return
            entry = Update(seq=self.seq + 1, at=time.time(), **fields)
            self.session = native
            self.seq += 1
            item = entry.model_dump()
            if entry.kind == "plan":
                self.plan = item
            self.items.appendleft(item)
            self.sizes.appendleft(len(json.dumps(item)))
            # Preserve the most recent plan even across a long series of commands.
            while len(self.items) > _LIMIT - 1 or sum(self.sizes) > MAX_BYTES // 2:
                self.items.pop()
                self.sizes.pop()
            self.dirty = True
            if not defer:
                self.flush()
        except (TypeError, KeyError, ValueError, RuntimeError, OverflowError):
            return

    def flush(self):
        if not self.dirty:
            return
        try:
            if self.directory.name != self.scope["attempt_id"] or self.directory.resolve() != self.directory:
                return
            items = list(self.items)
            if self.plan and self.plan["seq"] < items[-1]["seq"]:
                items.append(self.plan)
            private_json(self.directory / _FILENAME, dict(scope=self.scope, native=self.session, items=items))
            self.dirty = False
        except (OSError, ValueError, RuntimeError):
            # This view is advisory. Do not affect native lifecycle, evidence or billing.
            return


def _check(data, row):
    if not live(row):
        return None
    try:
        meta = json.loads(regular(data, row.id, "process.json", limit=4096))
        match = _CHECK.fullmatch(meta["phase"])
        if (
            not match
            or meta["generation"] != row.generation
            or not row.started_at <= meta["started_at"] <= time.time()
        ):
            return None
        raw = regular(data, row.id, meta["phase"] + ".log")
        # Ignore an incomplete last line (which could be half a secret).
        whole = raw[: raw.rfind(b"\n") + 1].decode("utf-8", "replace")
        return dict(
            kind=match[1],
            position=int(match[2]),
            started_at=meta["started_at"],
            output=_clean(whole, 4000),
            truncated=len(whole) > 4000,
        )
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def activity(data, row):
    result = dict(
        project_id=row.project_id,
        task_id=row.task_id,
        attempt_id=row.id,
        run_id=row.run_id,
        observed_at=time.time(),
        status=row.status,
        runtime=row.runtime,
        check=_check(data, row),
        items=[],
        truncated=False,
        state="missing",
    )
    try:
        stored = json.loads(regular(data, row.id, _FILENAME))
        expected = {k: row.id if k == "attempt_id" else getattr(row, k) for k in _KEYS}
        items = stored["items"]
        if (
            not row.native_session
            or stored["scope"] != expected
            or stored["native"] != row.native_session
            or not isinstance(items, list)
            or len(items) > _LIMIT
        ):
            raise ValueError
        entries = [Update.model_validate(item) for item in items]
        for entry in entries:
            entry.text = _clean(entry.text, 1500)
            entry.output = _clean(entry.output, 3000)
            for step in entry.plan or []:
                step.step = _clean(step.step, 300)
        result.update(
            state="available", items=entries, truncated=bool(entries and entries[0].seq > len(entries))
        )
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        result["state"] = "unavailable"
    return result
