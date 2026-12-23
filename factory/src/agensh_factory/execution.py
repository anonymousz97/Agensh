"""Host process cleanup and private crash evidence for one attempt."""

import json
import logging
import os
import signal
import subprocess
import tempfile
import time
import traceback
from pathlib import Path


class Unconfirmed(Exception):
    """Execution may still have side effects. Automatic retry is unsafe."""


class CleanupUnconfirmed(Unconfirmed):
    """The group leader exited but descendant termination could not be confirmed."""


def private_json(path: Path, document):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        try:
            json.dump(document, stream)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def diagnostic(directory, phase, generation, error):
    try:
        private_json(
            directory / "failure.json",
            {
                "phase": phase,
                "generation": generation,
                "at": time.time(),
                "traceback": "".join(traceback.format_exception(error))[-65536:],
            },
        )
    except OSError:
        logging.error("Could not save private failure for %s during %s", directory.name, phase)


def cleanup_group(process):
    """Reap the leader and verify disappearance of its group, including descendants."""
    try:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                process.wait(timeout=3)
                return
            except PermissionError:
                # Do not send another destructive signal after a denial.
                break
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                if sig == signal.SIGKILL:
                    raise
        # macOS can return EPERM briefly as descendants exit. Poll only the
        # original group and require ESRCH before releasing the assignment.
        deadline = time.monotonic() + 2
        while True:
            process.poll()  # Reap an exited leader even if signalling it was denied.
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                process.wait(timeout=3)
                return
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
            else:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Process group still present")
            time.sleep(0.05)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CleanupUnconfirmed("Cannot verify process group shutdown. Reconcile before retry") from error
