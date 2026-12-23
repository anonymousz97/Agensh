"""Disposable browser-test deployment; never uses the operator's real factory data."""

import tempfile
import threading
from pathlib import Path

import uvicorn
from pwdlib import PasswordHash

from agensh_factory.api import create_app
from agensh_factory.config import Settings
from agensh_factory.db import migrate
from agensh_factory.gitops import git
from agensh_factory.runner import Runner

with tempfile.TemporaryDirectory(prefix="agensh-browser-") as directory:
    root = Path(directory)
    repo = root / "fixture"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Browser fixture")
    git(repo, "config", "user.email", "browser@localhost")
    (repo / "README.md").write_text("Browser fixture only\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Browser fixture baseline")
    data = root / "state"
    data.mkdir()
    settings = Settings(
        data=data,
        database_url=f"sqlite:///{data / 'test.db'}",
        repository_root=root,
        username="operator",
        password_hash=PasswordHash.recommended().hash("browser-tests-only-123"),
        signing_key="browser-fixture-session-key-not-production",
        timeout=10,
    )
    migrate(settings.database_url)
    runner = Runner(settings)
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    try:
        uvicorn.run(create_app(settings), host="127.0.0.1", port=8790, log_level="warning")
    finally:
        runner.stopping.set()
        thread.join(timeout=15)
