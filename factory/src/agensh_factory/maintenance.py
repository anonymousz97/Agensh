"""One-host services share the deployment. Offline maintenance excludes them."""

import fcntl
import os
from contextlib import contextmanager

from .domain import Rejected
from .models import Control


@contextmanager
def access(settings, *, exclusive=False):
    descriptor = os.open(settings.data / "maintenance.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            fcntl.flock(descriptor, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Rejected(
                "Factory data directory in use. Stop API, worker and maintenance commands before offline operations"
            ) from None
        yield
    finally:
        os.close(descriptor)


def writable(db):
    control = db.get(Control, 1)
    if control is None:
        raise Rejected("Factory control row missing. Check the database")
    if control.restore_id:
        raise Rejected("Read-only after restore. Reconcile the archive on the operator host first")
    return control
