"""Reconcile a stopped receiver. Never adopt an interrupted revision as an accepted result."""

import json
import os
import time

from sqlalchemy import select

from .acp_dispatch import read_file, receipt
from .assignment import identity
from .domain import Rejected, audit
from .evidence import excerpt, index
from .models import Attempt, Project, Task
from .worktrees import observe


def archived(directory, filename):
    try:
        data = json.loads(read_file(directory / filename))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except FileNotFoundError:
        return None
    except (ValueError, TypeError, OSError, RecursionError):
        raise Rejected("Invalid archived " + filename + ". Verify private evidence before recovery") from None


def stopped(directory, row, *, archived_slot=None):
    if directory.resolve() != directory or (directory / "acp").is_symlink():
        raise Rejected("Unexpected assignment directory")
    process = archived(directory, "process.json")
    if process is not None:
        pid = process.get("pid")
        if type(pid) is not int or not 1 < pid < 2**31 or process.get("generation") != row.generation:
            raise Rejected("Invalid archived process group or generation")
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            pass
        except PermissionError:
            raise Rejected("Cannot establish whether archived process group stopped") from None
        except OSError:
            raise Rejected("Unable to inspect the archived process group") from None
        else:
            raise Rejected("Archived process group is still alive. Stop it and inspect before recovery")
    expected = archived(directory, "execution.receipt")
    if expected is None:
        if row.received_at is not None or process is not None or (directory / "acp").exists():
            raise Rejected("Execution receipt missing. Verify private evidence before recovery")
    elif expected != {**identity(row), "slot": archived_slot if archived_slot is not None else row.slot}:
        raise Rejected("Execution receipt belongs to a different assignment")
    return process


def collect(db, settings, row, directory, detail):
    summary = None
    if row.runtime == "agensh" and (directory / "acp").exists():
        from .acp_telemetry import ingest

        try:
            received = receipt(directory / "acp", row)
        except FileNotFoundError:
            received = None
        except (ValueError, TypeError, OSError, RecursionError):
            raise Rejected("Invalid native assignment receipt. Inspect the archived generation") from None
        if received and (
            received.get("state") not in ("received", "running", "failed", "completed")
            or (row.native_session and row.native_session != received.get("native_session"))
        ):
            raise Rejected("Native session receipt is incompatible with the lease")
        detail["events_imported"] = ingest(db, settings, row, finished=True)
        if received and row.native_session and row.native_session != received.get("native_session"):
            raise Rejected("Native session evidence does not match the receipt")
        detail["receiver"] = received["state"] if received else "missing"
        if detail["receiver"] == "completed" and row.native_session:
            summary = received.get("summary")
        if (
            not received
            or detail["receiver"] in ("received", "running")
            or received.get("telemetry_write_failures")
        ):
            row.telemetry_error = row.telemetry_error or "Incomplete native receipt after interruption"
    if row.runtime in ("codex", "antigravity") and (directory / "agent.log").exists():
        from .runner import Runner

        Runner.capture_usage(db, row, directory / "agent.log")
    if row.workspace:
        row.checkout = observe(settings, row.id, row.workspace)
    index(db, row, agent_text=summary)


def recover_attempt(db, settings, attempt_id, reason, confirmed, *, close_unmerged=False):
    from .publication import reconcile
    from .verification import record_tester_retry_version

    pid = db.scalar(select(Attempt.project_id).where(Attempt.id == attempt_id))
    if pid:
        db.get(Project, pid, with_for_update=True)
    row = db.get(Attempt, attempt_id, with_for_update=True, populate_existing=True)
    if row is None or row.id != attempt_id or row.status != "unknown":
        raise Rejected("Only an unknown attempt can be recovered")
    if not confirmed or len(reason.strip()) < 5:
        raise Rejected("Inspect process state, provide a reason and --confirm-stopped")
    directory = settings.data / "attempts" / row.id
    process = stopped(directory, row)
    detail = {
        "reason": excerpt(reason, 2000),
        "generation": row.generation,
        "run_id": row.run_id,
        "slot": row.slot,
        "phase": excerpt(process.get("phase") or "unknown", 80) if process else None,
    }
    collect(db, settings, row, directory, detail)
    reconcile(db, settings, row, detail, close_unmerged=close_unmerged)
    row.status, row.ended_at = "failed", time.time()
    row.slot, row.lease_until = None, None
    row.error = "Operator reconciled stopped process: " + detail["reason"]
    task = db.get(Task, row.task_id, with_for_update=True)
    if task.status == "blocked" and row.request_version in (None, task.version - 3, task.version - 2):
        task.status, task.version, task.updated_at = "failed", task.version + 1, time.time()
        record_tester_retry_version(row, task.version)
    audit(db, row.project_id, "attempt.recovered", settings.username, detail, row.id)
