"""Publish bounded, filtered snapshots while check output grows anonymously."""

import os
import tempfile
from pathlib import Path

from .activity_io import MAX_BYTES
from .evidence import filter_check_output


class CheckOutput:
    def __init__(self, path, stream):
        self.path = path
        self.fd = stream.fileno()
        self.observed = 0
        self.published = 0

    def snapshot(self, size, *, finished=False):
        if not finished and size == self.observed:
            return
        if size > MAX_BYTES:
            if self.published > MAX_BYTES:
                return
            safe = b"[check output exceeded excerpt limit]\n"
            end = size
        else:
            # A positional read leaves the subprocess's write offset untouched.
            raw = os.pread(self.fd, size, 0)
            if not finished:
                # Never publish a partial line. It might still grow into a secret.
                raw = raw[: raw.rfind(b"\n") + 1]
                if len(raw) == self.published:
                    self.observed = size
                    return
            end = len(raw)
            safe = filter_check_output(raw.decode("utf-8", "replace")).encode("utf-8")
            if raw.endswith(b"\n"):
                safe += b"\n"
            if len(safe) > MAX_BYTES:
                safe = b"[check output exceeded excerpt limit]\n"
        # Keep the previous safe snapshot available even if the worker dies mid-write.
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as output:
            try:
                output.write(safe)
                output.flush()
                os.replace(output.name, self.path)
            finally:
                Path(output.name).unlink(missing_ok=True)
        self.observed, self.published = size, end
