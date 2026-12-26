"""Server-owned configuration. No project credentials enter browser responses."""

import json
import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path

from pwdlib import PasswordHash
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def file_secret(name):
    path = os.environ.get(name)
    if path is None:
        return None
    try:
        with os.fdopen(os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError
            raw = stream.read(16385)
        value = raw.decode("utf-8").removesuffix("\n").removesuffix("\r")
        if not value or len(raw) > 16384 or any(c in value for c in ("\n", "\r", "\x00")):
            raise ValueError
        return value
    except (OSError, ValueError):
        raise RuntimeError(f"Check {name}. Expected one non-empty line in a regular file") from None


def database_url(data):
    url = os.environ.get("FACTORY_DATABASE_URL", f"sqlite:///{data / 'factory.db'}")
    password = file_secret("FACTORY_DATABASE_PASSWORD_FILE")
    if password is None:
        return url
    try:
        target = make_url(url)
        if target.drivername != "mysql+pymysql" or target.password is not None or "password" in target.query:
            raise ValueError
        return target.set(password=password).render_as_string(hide_password=False)
    except (ValueError, ArgumentError):
        raise RuntimeError(
            "FACTORY_DATABASE_PASSWORD_FILE requires a password-free mysql+pymysql URL"
        ) from None


@dataclass(frozen=True)
class Settings:
    data: Path
    database_url: str
    repository_root: Path
    username: str
    password_hash: str
    signing_key: str
    secure_cookie: bool = False
    max_workers: int = 2
    timeout: int = 300
    adaptive_timeout: bool = False
    codex_binary: str = "codex"
    agensh_root: Path = Path(__file__).resolve().parents[3]
    agy_binary: str = ""
    mgy_binary: str = "mgy"

    def __post_init__(self):
        # Match Settings.load even for programmatic hosts (e.g. /var vs /private/var on macOS).
        object.__setattr__(self, "data", self.data.resolve())
        object.__setattr__(self, "repository_root", self.repository_root.resolve())
        if not 1 <= self.max_workers <= 32:
            raise ValueError("FACTORY_MAX_WORKERS must be between 1 and 32")
        if not 1 <= self.timeout <= 86400:
            raise ValueError("FACTORY_TASK_TIMEOUT must be between 1 and 86400 seconds")

    @classmethod
    def load(cls):
        data = Path(os.environ.get("FACTORY_DATA", "out/factory")).resolve()
        data.mkdir(parents=True, exist_ok=True)
        data.chmod(0o700)
        path = data / "operator.json"
        if not path.exists():
            raise RuntimeError("Run 'factory init' first to configure the operator account")
        account = json.loads(path.read_text())
        return cls(
            data=data,
            database_url=database_url(data),
            repository_root=Path(os.environ.get("FACTORY_REPOSITORY_ROOT", str(Path.cwd().parent))).resolve(),
            username=account["username"],
            password_hash=account["password_hash"],
            signing_key=account["signing_key"],
            secure_cookie=os.environ.get("FACTORY_SECURE_COOKIE") == "1",
            max_workers=int(os.environ.get("FACTORY_MAX_WORKERS", "2")),
            timeout=int(os.environ.get("FACTORY_TASK_TIMEOUT", "300")),
            adaptive_timeout="FACTORY_TASK_TIMEOUT" not in os.environ,
            codex_binary=os.environ.get("FACTORY_CODEX_BINARY", "codex"),
            agy_binary=os.environ.get("FACTORY_AGY_BINARY", "agy"),
            mgy_binary=os.environ.get("FACTORY_MGY_BINARY", "mgy"),
            agensh_root=Path(
                os.environ.get("FACTORY_AGENSH_ROOT", str(Path(__file__).resolve().parents[3]))
            ).resolve(),
        )


def initialize(data: Path, username: str, password: str):
    if not username.strip() or len(username) > 120:
        raise ValueError("Username must contain 1–120 nonblank characters")
    if not 12 <= len(password) <= 1000:
        raise ValueError("Operator password must contain 12–1000 characters")
    data.mkdir(parents=True, exist_ok=True)
    data.chmod(0o700)
    path = data / "operator.json"
    record = dict(
        username=username,
        password_hash=PasswordHash.recommended().hash(password),
        signing_key=secrets.token_urlsafe(48),
    )
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump(record, stream)
