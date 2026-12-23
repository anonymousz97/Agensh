"""One fenced assignment receiver using Agensh AcpClient + EventTap + Codex ACP adapter.

An exclusive receipt is persisted before any session or prompt is opened. Replaying
the command cannot execute it again, even after the receiver process crashes.
"""

import argparse
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path


def publish(path, value):
    temp = path.with_suffix(".tmp")
    with temp.open("w") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)
    sync_directory(path.parent)


def sync_directory(directory):
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def receive(config, directory):
    root = Path(config["agensh_root"])
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "core/agent"))
    from acp_events import EventTap
    from skills.infra.acp import AcpClient

    receipt = directory / "receipt.json"
    identity = {key: config[key] for key in ("run_id", "attempt_id", "generation", "task_id")}
    # Refuse reuse of this immutable assignment directory, including completed receipts.
    with os.fdopen(os.open(receipt, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        json.dump({**identity, "state": "received", "at": time.time()}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    sync_directory(directory)
    import uuid

    boot = uuid.uuid4().hex

    class AssignmentTap(EventTap):
        def emit(self, event, **fields):
            super().emit(event, emitter=boot, **fields)

    tap = AssignmentTap(directory, config["attempt_id"], input_chars=0)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    class Client(AcpClient):
        def start(self):
            if getattr(self, "_opened", False):
                from skills.infra.acp import AcpError

                raise AcpError(
                    "Assignment receiver cannot open a second native session; reconcile before retry"
                )
            self._opened = True
            return super().start()

        def record(self, direction, message):
            super().record(direction, message)
            line = json.dumps(message)
            if direction == "to_agent":
                tap.to_harness([line])
            else:
                tap.from_harness([line])
                update = (message.get("params") or {}).get("update") or {}
                if update.get("sessionUpdate") == "usage_update":
                    tap.emit("model.usage", usage=update["usage"], model=update.get("model", "unknown"))
                elif update.get("sessionUpdate") == "usage_warning":
                    tap.emit("model.usage_warning", reason="Native usage counter unavailable/reset")

    command = [
        sys.executable,
        "-I",
        "-u",
        "-m",
        "agensh_factory.acp_worker",
        "--adapter",
        str(directory / "assignment.json"),
    ]
    client = Client(
        command, str(Path.cwd()), transcript=directory / "transcript.jsonl", stderr=directory / "adapter.log"
    )
    outcome = []

    def prompt():
        try:
            outcome.append(client.prompt(config["prompt"], timeout=config["timeout"], grace=5))
        except Exception as error:
            outcome.append(error)

    tap.begin_session(config["generation"], config["run_id"])
    thread = None
    state = "failed"
    try:
        client.start()
        tap.emit("session.native", native_session=client.session)
        publish(
            receipt, {**identity, "state": "running", "native_session": client.session, "at": time.time()}
        )
        thread = threading.Thread(target=prompt, daemon=True)
        thread.start()
        deadline = time.monotonic() + config["timeout"] + 10
        while thread.is_alive():
            if stop.is_set() or time.monotonic() >= deadline:
                client.cancel()
                thread.join(timeout=5)
                break
            thread.join(timeout=0.1)
        if thread.is_alive():
            raise RuntimeError("ACP turn did not confirm cancellation")
        reply = outcome[0] if outcome else None
        if stop.is_set():
            raise RuntimeError("ACP assignment cancelled")
        if reply is None or isinstance(reply, Exception) or not reply.ok:
            raise RuntimeError(
                str(reply)
                if isinstance(reply, Exception)
                else getattr(reply, "error", None) or "ACP turn failed"
            )
        state = "completed"
    finally:
        native_session = client.session
        client.close()
        if thread:
            thread.join(timeout=2)
        tap.end_session(state)
        publish(
            receipt,
            {
                **identity,
                "state": state,
                "native_session": native_session,
                "telemetry_write_failures": tap.failed,
                "at": time.time(),
            },
        )
    return state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("assignment", nargs="?")
    parser.add_argument("--adapter")
    args = parser.parse_args()
    path = Path(args.adapter or args.assignment).resolve()
    config = json.loads(path.read_text())
    if args.adapter:
        from .acp_runtime import serve

        serve(Path(config["agensh_root"]), config)
    else:
        receive(config, path.parent)


if __name__ == "__main__":
    main()
