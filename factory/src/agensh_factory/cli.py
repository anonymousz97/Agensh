"""Operator entrypoint; API and runner are deliberately separate processes."""

import argparse
import getpass
import json
import os
import signal
from pathlib import Path

from .config import Settings, file_secret, initialize
from .db import connect, migrate


def main():
    parser = argparse.ArgumentParser(prog="factory")
    sub = parser.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init")
    init.add_argument("--username", default="operator")
    sub.add_parser("migrate")
    for name in ("backup", "verify-backup"):
        archive = sub.add_parser(name)
        archive.add_argument("directory", type=Path)
    restore = sub.add_parser("restore")
    restore.add_argument("directory", type=Path)
    restore.add_argument("--map-source", action="append", default=[], metavar="PROJECT_ID=SOURCE")
    release = sub.add_parser("reconcile-restore")
    release.add_argument("archive_id")
    release.add_argument("--reason", required=True)
    release.add_argument("--confirm-old-host-stopped", action="store_true")
    release.add_argument("--confirm-publications-reviewed", action="store_true")
    cleanup = sub.add_parser("retention", help="Preview old log removal for one offline project")
    cleanup.add_argument("--project-id", required=True)
    cleanup.add_argument("--older-than-days", required=True, type=int)
    cleanup.add_argument("--apply", action="store_true", help="Delete the selected logs")
    cleanup.add_argument("--expire-excerpts", action="store_true", help="Also expire old evidence text")
    sub.add_parser("index-checkouts", help="Refresh finished worker checkout observations on the runner host")
    sub.add_parser("index-evidence", help="Index redacted check excerpts for completed historical attempts")
    archived = sub.add_parser(
        "index-session", help="Rebuild the turn index for a verified terminal ACP archive"
    )
    archived.add_argument("attempt_id")
    price = sub.add_parser("add-price", help="Publish rates per million tokens for future imports")
    for field in (
        "provider",
        "model",
        "version",
        "currency",
        "input-rate",
        "read-rate",
        "write-rate",
        "output-rate",
    ):
        price.add_argument("--" + field, required=True)
    price.add_argument(
        "--effective-at", required=True, help="ISO 8601 date and time with an explicit UTC offset"
    )
    for action in ("add-user", "reset-password"):
        account = sub.add_parser(action)
        account.add_argument("username")
        account.add_argument("--password-stdin", action="store_true")
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8787, type=int)
    sub.add_parser("worker")
    recover = sub.add_parser("recover")
    recover.add_argument("attempt_id")
    recover.add_argument("--reason", required=True)
    recover.add_argument("--confirm-stopped", action="store_true")
    recover.add_argument(
        "--close-unmerged-pr",
        action="store_true",
        help="Close the verified unmerged PR of this interrupted assignment",
    )
    export = sub.add_parser("export")
    export.add_argument("project_id")
    export.add_argument("destination", type=Path)
    ledger = sub.add_parser("import-usage")
    ledger.add_argument("project_id")
    ledger.add_argument("path", type=Path)
    ledger.add_argument("--source-id", required=True)
    ledger.add_argument("--attempt-id")
    ledger.add_argument("--generation")
    ledger.add_argument("--snapshot", type=Path, help="Optional server-saved /usage JSON for reconciliation")
    args = parser.parse_args()
    if args.action == "verify-backup":
        from .backup import verify
        from .domain import Rejected

        try:
            summary = verify(args.directory)
        except Rejected as error:
            parser.error(str(error))
        print("Verified", summary["id"], "schema", summary["schema"], "projects", len(summary["projects"]))
        return
    if args.action == "init":
        if "FACTORY_INIT_PASSWORD" in os.environ and "FACTORY_INIT_PASSWORD_FILE" in os.environ:
            parser.error("Choose one bootstrap password source")
        try:
            password = (
                file_secret("FACTORY_INIT_PASSWORD_FILE")
                or os.environ.get("FACTORY_INIT_PASSWORD")
                or getpass.getpass("Operator password (12+ characters): ")
            )
            initialize(Path(os.environ.get("FACTORY_DATA", "out/factory")).resolve(), args.username, password)
        except FileExistsError:
            parser.error("Operator already configured. Check FACTORY_DATA")
        except (ValueError, RuntimeError) as error:
            parser.error(str(error))
        print("Operator initialized. Run 'factory migrate', then 'factory serve' and 'factory worker'.")
        return
    from .domain import Rejected
    from .maintenance import access, writable

    settings = Settings.load()
    exclusive = args.action in ("migrate", "backup", "restore", "reconcile-restore", "retention") or (
        args.action == "reset-password" and args.username == settings.username
    )
    try:
        with access(settings, exclusive=exclusive):
            # An operator password change could have completed while acquiring the shared lock.
            if args.action == "serve":
                settings = Settings.load()
            if args.action not in ("migrate", "serve", "worker", "restore", "reconcile-restore", "export"):
                engine, sessions = connect(settings.database_url)
                try:
                    with sessions() as db:
                        writable(db)
                finally:
                    engine.dispose()
            perform(parser, args, settings)
    except Rejected as error:
        parser.error(str(error))


def perform(parser, args, settings):
    if args.action == "migrate":
        migrate(settings.database_url)
    elif args.action == "backup":
        from .backup import backup

        engine, sessions = connect(settings.database_url)
        try:
            summary = backup(settings, sessions, args.directory)
        finally:
            engine.dispose()
        print("Backup complete", summary["id"], "projects", len(summary["projects"]))
    elif args.action in ("restore", "reconcile-restore"):
        from .db import write
        from .restore import restore
        from .restore_state import release

        engine, sessions = connect(settings.database_url)
        try:
            if args.action == "restore":
                archive, count = restore(settings, sessions, args.directory, args.map_source)
                print("Restored", archive, "read-only. Held attempts", count)
            else:
                with write(sessions) as db:
                    count = release(
                        db,
                        settings,
                        args.archive_id,
                        args.reason,
                        args.confirm_old_host_stopped,
                        args.confirm_publications_reviewed,
                    )
                print("Reconciled", args.archive_id, "retired attempts", count, "admission remains paused")
        finally:
            engine.dispose()
    elif args.action == "retention":
        from .retention import prune

        engine, sessions = connect(settings.database_url)
        try:
            summary = prune(
                settings,
                sessions,
                args.project_id,
                args.older_than_days,
                apply=args.apply,
                expire_excerpts=args.expire_excerpts,
                emit=lambda item: print(json.dumps(item)),
            )
            print(json.dumps(summary))
        finally:
            engine.dispose()
    elif args.action == "index-checkouts":
        from .worktrees import refresh

        engine, sessions = connect(settings.database_url)
        try:
            print("Observed checkouts", refresh(sessions, settings))
        finally:
            engine.dispose()
    elif args.action == "index-evidence":
        from .evidence import backfill

        engine, sessions = connect(settings.database_url)
        try:
            print("Indexed check excerpts", backfill(sessions))
        finally:
            engine.dispose()
    elif args.action == "index-session":
        from .acp_telemetry import index_archive

        engine, sessions = connect(settings.database_url)
        try:
            with sessions.begin() as db:
                count = index_archive(db, settings, args.attempt_id)
        finally:
            engine.dispose()
        print(f"Indexed {count} historical events. Usage was not changed.")
    elif args.action == "add-price":
        from datetime import datetime

        from .pricing import publish

        engine, sessions = connect(settings.database_url)
        try:
            date = datetime.fromisoformat(args.effective_at)
            if date.tzinfo is None:
                raise ValueError("Specify a UTC offset for --effective-at")
            with sessions.begin() as db:
                row = publish(
                    db,
                    provider=args.provider,
                    model=args.model,
                    version=args.version,
                    currency=args.currency,
                    effective_at=date.timestamp(),
                    input_rate=args.input_rate,
                    read_rate=args.read_rate,
                    write_rate=args.write_rate,
                    output_rate=args.output_rate,
                )
            print("Price published", row.version, row.currency)
        except ValueError as error:
            parser.error(str(error))
        finally:
            engine.dispose()
    elif args.action in ("add-user", "reset-password"):
        import sys

        from .auth import create_account, reset_operator, reset_password

        password = (
            sys.stdin.readline().rstrip("\r\n") if args.password_stdin else getpass.getpass("New password: ")
        )
        engine, sessions = connect(settings.database_url)
        try:
            if args.action == "reset-password" and args.username == settings.username:
                reset_operator(sessions, settings, password)
            else:
                with sessions.begin() as db:
                    if args.action == "add-user":
                        create_account(db, settings, args.username, password)
                    else:
                        reset_password(db, args.username, password)
        except ValueError as error:
            parser.error(str(error))
        finally:
            engine.dispose()
        print(
            "Account provisioned without project access."
            if args.action == "add-user"
            else "Password updated. Previous sessions revoked."
        )
    elif args.action == "serve":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(settings), host=args.host, port=args.port)
    elif args.action == "worker":
        from .runner import Runner

        runner = Runner(settings)
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: runner.stopping.set())
        runner.run()
    elif args.action == "import-usage":
        from .ledger import observe_snapshot
        from .models import UsageFeed
        from .telemetry import import_ledger

        engine, sessions = connect(settings.database_url)
        added = 0
        try:
            for _ in range(1000):
                with sessions.begin() as db:
                    added += import_ledger(
                        db,
                        args.project_id,
                        args.path,
                        args.source_id,
                        attempt_id=args.attempt_id,
                        generation=args.generation,
                    )
                    feed = db.get(UsageFeed, (args.project_id, args.source_id))
                    if feed.state != "catching_up":
                        break
            if args.snapshot:
                if args.snapshot.stat().st_size > 1024 * 1024:
                    raise ValueError("Snapshot too large")
                with sessions.begin() as db:
                    snapshot = observe_snapshot(
                        db, args.project_id, args.source_id, json.loads(args.snapshot.read_text())
                    )
                    print("Snapshot reconciliation", snapshot["state"])
            print(f"Imported {added} new records. Source {feed.state} at byte {feed.offset}")
            if feed.state not in ("ready", "partial"):
                parser.error("Inspect ledger availability or bind a fresh ID after rotation")
        finally:
            engine.dispose()
    elif args.action == "recover":
        from .db import write
        from .domain import Rejected
        from .recovery import recover_attempt

        engine, sessions = connect(settings.database_url)
        try:
            with write(sessions) as db:
                recover_attempt(
                    db,
                    settings,
                    args.attempt_id,
                    args.reason,
                    args.confirm_stopped,
                    close_unmerged=args.close_unmerged_pr,
                )
        except Rejected as error:
            parser.error(str(error))
        finally:
            engine.dispose()
        print("Attempt reconciled. Retry creates a new attempt from the current task revision.")
    elif args.action == "export":
        from .domain import get_project
        from .gitops import git, mirror_path

        engine, sessions = connect(settings.database_url)
        with sessions.begin() as db:
            project = get_project(db, args.project_id)
            destination = args.destination.resolve()
            destination.parent.mkdir(parents=True, exist_ok=True)
            git(
                destination.parent,
                "clone",
                "--no-local",
                "--branch",
                project.base_branch,
                "--",
                str(mirror_path(settings, project)),
                str(destination),
                timeout=120,
            )
            print(f"Accepted factory branch exported to {destination}. No upstream push performed.")
        engine.dispose()


if __name__ == "__main__":
    main()
