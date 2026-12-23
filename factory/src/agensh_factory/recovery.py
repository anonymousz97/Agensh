"""Manual reconciliation boundary for an attempt whose receiver outcome is unknown."""

import json
import os
import time

from .domain import Rejected, audit
from .models import Attempt, Task


def recover_attempt(db, settings, attempt_id, reason, confirmed):
    row = db.get(Attempt, attempt_id, with_for_update=True)
    if row is None or row.status != "unknown":
        raise Rejected("Only an unknown attempt can be recovered")
    if not confirmed or len(reason.strip()) < 5:
        raise Rejected("Inspect process state, provide a reason and --confirm-stopped")
    metadata = settings.data / "attempts" / row.id / "process.json"
    if metadata.exists():
        pid = int(json.loads(metadata.read_text())["pid"])
        if pid <= 1:
            raise Rejected("Invalid archived process group")
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            pass
        except PermissionError:
            raise Rejected("Cannot establish whether archived process group stopped") from None
        else:
            raise Rejected("Archived process group is still alive; stop it and inspect before recovery")
    row.status, row.ended_at = "failed", time.time()
    row.slot, row.lease_until = None, None
    row.error = "Operator reconciled stopped process: " + reason[:2000]
    task = db.get(Task, row.task_id)
    if task.status == "blocked" and row.request_version in (None, task.version - 3, task.version - 2):
        task.status, task.version, task.updated_at = "failed", task.version + 1, time.time()
    audit(db, row.project_id, "attempt.recovered", settings.username, {"reason": reason}, row.id)
