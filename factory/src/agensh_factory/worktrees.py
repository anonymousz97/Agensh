"""The API sees last-observed revisions, never the runner's directory names."""

import re
import time

from sqlalchemy import select

from .git_read import SHA, read
from .gitops import GitError
from .models import Attempt


def observe(settings, attempt_id, workspace):
    result = {"state": "unavailable", "seen_at": time.time()}
    if not re.fullmatch("[a-f0-9]{32}", attempt_id):
        return result
    path = settings.data / "attempts" / attempt_id / "work"
    try:
        if str(path) != workspace or path.resolve() != path or (path / ".git").is_symlink():
            return result
        if not path.exists():
            return {**result, "state": "missing"}
        # Never discover a repository in a parent checkout. Do not ask Git to run
        # status filters, initialize submodules, read file contents or refresh its index.
        if not (path / ".git").is_dir():
            return result
        args = ("--git-dir=.git", "rev-parse", "--verify", "HEAD")
        sha = read(path, *args, timeout=1, limit=100).decode().strip()
        branch = (
            read(path, "--git-dir=.git", "rev-parse", "--symbolic-full-name", "HEAD", timeout=1, limit=4096)
            .decode()
            .strip()
        )
        if SHA.fullmatch(sha) and (branch == "HEAD" or branch.startswith("refs/heads/")):
            return {
                **result,
                "state": "observed",
                "sha": sha,
                "branch": branch.removeprefix("refs/heads/") if branch != "HEAD" else None,
            }
    except (OSError, RuntimeError, ValueError, GitError):
        pass
    return result


def refresh(sessions, settings):
    updated = 0
    cursor = ""
    while True:
        with sessions() as db:
            rows = db.execute(
                select(Attempt.id, Attempt.workspace)
                .where(
                    Attempt.workspace.is_not(None),
                    Attempt.id > cursor,
                    Attempt.status.in_(
                        (
                            "review",
                            "accepted",
                            "rejected",
                            "failed",
                            "cancelled",
                            "question",
                            "planned",
                            "tested",
                            "staged",
                        )
                    ),
                )
                .order_by(Attempt.id)
                .limit(50)
            ).all()
        if not rows:
            return updated
        for attempt_id, path in rows:
            cursor = attempt_id
            observation = observe(settings, attempt_id, path)
            with sessions.begin() as db:
                current = db.get(Attempt, attempt_id, with_for_update=True)
                if (
                    current
                    and current.workspace == path
                    and (current.checkout or {}).get("state") != "retired"
                ):
                    current.checkout = observation
                    updated += 1
