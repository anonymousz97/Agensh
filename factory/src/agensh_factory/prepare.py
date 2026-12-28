"""Versioned run preparation. No subprocess, Git or Docker operation runs in a DB transaction."""

import json
import time

from sqlalchemy import or_, select, update

from .db import write
from .domain import Rejected, audit
from .execution import private_json
from .models import Attempt, Project, Run, identifier
from .preflight import ProviderUnavailable, probe
from .runs import settle

LEASE_SECONDS = 300
RETRY_DELAYS = (15, 60)


class Superseded(Exception):
    pass


def policy(settings, run, project, report):
    path = settings.data / "runs" / run.id
    if path.resolve() != path:
        raise Rejected("Invalid run directory")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    snapshot = {
        key: getattr(run, key)
        for key in (
            "project_id",
            "runtime",
            "harness",
            "model",
            "delivery",
            "checks",
            "workers",
            "timeout",
            "duration",
            "grace_seconds",
            "on_exhaustion",
            "reservation_tokens",
        )
    }
    if run.auto_recover or run.workflow == "parallel":
        snapshot.update(auto_recover=run.auto_recover, workflow=run.workflow)
    if run.runtime == "antigravity":
        snapshot["mgy_profile"] = run.mgy_profile
    if run.delivery == "github":
        snapshot["github"] = {**run.github_config, "identity": report["github"]}
    if run.effort:
        snapshot["effort"] = run.effort
    snapshot.update(
        run_id=run.id, base_branch=project.base_branch, harness_version=report.get("harness_version")
    )
    for key in ("gitea_image_id", "ci_image_id", "control_engine", "ci_engine", "ci_separate"):
        if key in report.get("docker", {}):
            snapshot[key] = report["docker"][key]
    document = path / "policy.json"
    if document.exists():
        if document.is_symlink() or json.loads(document.read_text()) != snapshot:
            raise Rejected("Run policy or executable version changed. Create a new run")
    else:
        private_json(document, snapshot)
    return path


def scope(db, run_id, version, token):
    return db.scalar(
        select(Run)
        .where(
            Run.id == run_id,
            Run.prepare_token == token,
            Run.prepare_until > time.time(),
            Run.version == version,
        )
        .with_for_update()
    )


def claim(sessions, run_id):
    now = time.time()
    token = identifier()
    with write(sessions) as db:
        won = db.execute(
            update(Run)
            .where(
                Run.id == run_id,
                Run.state.in_(["starting", "checking", "stopping", "blocked"]),
                or_(Run.prepare_until.is_(None), Run.prepare_until <= now),
            )
            .values(prepare_token=token, prepare_until=now + LEASE_SECONDS)
        )
        if not won.rowcount:
            return None
        run = db.get(Run, run_id)
        if run.state in ("stopping", "blocked"):
            if (
                run.delivery != "gitea"
                or run.desired_state != "stopped"
                or (run.checkpoint or {}).get("phase") == "offline"
                or db.scalar(
                    select(Attempt.id)
                    .where(
                        Attempt.run_id == run.id,
                        Attempt.status.in_(["running", "unknown", "accepting", "queued"]),
                    )
                    .limit(1)
                )
            ):
                run.prepare_token = run.prepare_until = None
                return None
        phase = "shutdown" if run.desired_state == "stopped" else "preflight"
        prior = run.checkpoint or {}
        run.checkpoint = {"phase": phase, "at": now, "version": run.version}
        if prior.get("version") == run.version and "round" in prior:
            run.checkpoint["round"] = prior["round"]
        return run, db.get(Project, run.project_id)


def execute(sessions, settings, run, project):
    def progress(phase):
        with write(sessions) as db:
            current = scope(db, run.id, run.version, run.prepare_token)
            if not current or current.desired_state != run.desired_state:
                raise Superseded()
            current.prepare_until = time.time() + LEASE_SECONDS
            current.checkpoint = {"phase": phase, "at": time.time(), "version": run.version}

    finished = False
    report = None
    error = None
    unavailable = False
    checked = run.state == "checking"
    stop = run.desired_state == "stopped"
    try:
        if stop:
            from .stack import shutdown

            shutdown(settings, run)
        else:
            report = probe(settings, project, run)
            if not checked:
                progress("render")
                directory = policy(settings, run, project, report)
                if run.delivery == "gitea":
                    from .stack import provision

                    provision(settings, run, project, directory, report, progress)
        finished = True
    except Superseded:
        return
    except Rejected as failure:
        unavailable = isinstance(failure, ProviderUnavailable)
        error = str(failure)[:500]
    except Exception as failure:
        error = f"Run operation failed ({type(failure).__name__}). Check host permissions and runtime availability"
    finally:
        # A stop/pause may have won while a slow external operation was running.
        with write(sessions) as db:
            # Match the supervisor's Project -> Run order. InnoDB also locks the
            # parent project when the checkpoint event's foreign key is checked.
            db.get(Project, run.project_id, with_for_update=True)
            current = db.scalar(
                select(Run).where(Run.id == run.id, Run.prepare_token == run.prepare_token).with_for_update()
            )
            if current:
                valid = (
                    current.version == run.version
                    and current.desired_state == run.desired_state
                    and current.prepare_until > time.time()
                )
                current.prepare_token = current.prepare_until = None
                if valid and (error or finished):
                    complete(db, current, checked, stop, error, report, unavailable=unavailable)


def complete(db, run, checked, stop, error, report, *, unavailable=False):
    now = time.time()
    if stop:
        phase = "stop_unknown" if error else "offline"
        if error:
            run.state = "blocked"
            run.reason = error
    else:
        run.reason = error
        run.preflight = report or {"ok": False, "at": now, "runtime": run.runtime}
        if not error and run.delivery == "github":
            run.github_config = {**run.github_config, "identity": report["github"]}
        count = (run.checkpoint or {}).get("round", 0)
        if unavailable and run.auto_recover and not checked and count < len(RETRY_DELAYS):
            # No outstanding preparation lease. A pause or stop supersedes this delay immediately.
            run.prepare_until = now + RETRY_DELAYS[count]
            run.checkpoint = dict(
                phase="provider_retry",
                at=now,
                version=run.version,
                round=count + 1,
                retry_at=run.prepare_until,
            )
            audit(db, run.project_id, "run.provider_retry", "runner", {"run_id": run.id, **run.checkpoint})
            return
        if error:
            phase = "failed"
            run.state = "draft" if checked else "failed"
        elif checked:
            phase = "checked"
            run.state = "draft"
        else:
            phase = "ready"
            run.state = "running"
            run.started_at = run.started_at or now
    run.checkpoint = {"phase": phase, "at": now, "version": run.version}
    audit(db, run.project_id, "run.checkpoint", "runner", {"run_id": run.id, **run.checkpoint})
    if error or checked:
        settle(db, run, now)


def advance(sessions, settings):
    with write(sessions) as db:
        db.execute(
            update(Run).where(Run.prepare_until <= time.time()).values(prepare_token=None, prepare_until=None)
        )
        pending = list(
            db.scalars(
                select(Run.id)
                .where(
                    Run.prepare_token.is_(None),
                    Run.prepare_until.is_(None),
                    or_(
                        Run.state.in_(["starting", "checking"]),
                        (Run.delivery == "gitea")
                        & (Run.desired_state == "stopped")
                        & Run.state.in_(["stopping", "blocked"]),
                    ),
                )
                .order_by(Run.created_at)
                .limit(32)
            )
        )
    for key in pending:
        claimed = claim(sessions, key)
        if claimed:
            execute(sessions, settings, *claimed)
