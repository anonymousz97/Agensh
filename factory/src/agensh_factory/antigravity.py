"""Worker-side Antigravity CLI discovery and explicit, per-process mgy account selection."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .domain import Rejected, worker_harness
from .models import WorkerSnapshot

DEFAULT = "@default"
RESERVED = set(
    "new list help login logout import export delete remove rm fork export-conversation export-conv "
    "import-conversation import-conv quote quotes quota quotas conversations history chats".split()
)
PROFILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .()+_/-]{0,119}")
REFRESH = 180
REQUIRED = {
    "--model",
    "--no-server",
    "--mode",
    "--sandbox",
    "--disable-slash-commands",
    "--input-format",
    "--output-format",
    "--settings",
    "stream-json",
}


def profiles_root():
    home = os.environ.get("REAL_HOME") or str(Path.home()).split("/.config/multigravity-profiles/")[0]
    return Path(
        os.environ.get("MULTIGRAVITY_PROFILES_DIR") or Path(home) / ".config/multigravity-profiles"
    ).resolve()


def environment(profile):
    # mgy's launch wrapper also rewrites symlinks and macOS keychain settings. Only reproduce the
    # HOME selection for existing profiles. Never run setup, login, logout or change os.environ.
    home = Path.home()
    if profile != DEFAULT:
        if not profile or not PROFILE.fullmatch(profile) or profile in RESERVED:
            raise Rejected("Invalid mgy profile")
        home = profiles_root() / profile
        if not home.is_dir() or home.is_symlink():
            raise Rejected("The selected mgy profile is missing or unsafe. Check mgy list on the worker")
    keys = ("PATH", "USER", "LOGNAME", "LANG", "LC_ALL", "SHELL", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    return dict(env, HOME=str(home), USERPROFILE=str(home), GH_CONFIG_DIR=os.devnull)


def query(binary, arg, env):
    """No repo configuration, stdin, stderr, arbitrary command or credentials in a capability sample."""
    try:
        with tempfile.TemporaryDirectory(prefix="factory-discovery-") as cwd, tempfile.TemporaryFile() as out:
            result = subprocess.run(
                [os.path.abspath(binary), arg],
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                # agy 1.6.4 prints its option list to stderr. Never mix diagnostics into profile data.
                stderr=subprocess.STDOUT if arg == "--help" else subprocess.DEVNULL,
                timeout=8,
            )
            if result.returncode == 0 and out.tell() <= 256 * 1024:
                out.seek(0)
                return out.read().decode("utf-8")
    except (OSError, UnicodeError, subprocess.SubprocessError):
        pass
    return ""


def profiles(settings):
    binary = shutil.which(settings.mgy_binary) if settings.mgy_binary else None
    if not binary:
        return [DEFAULT]
    env = environment(DEFAULT)
    env["MULTIGRAVITY_PROFILES_DIR"] = str(profiles_root())
    lines = query(binary, "list", env).splitlines()
    if not lines or lines[0] != "Available profiles:":
        return []
    return list(dict.fromkeys(p for p in lines[1:] if PROFILE.fullmatch(p) and p not in RESERVED))[:32]


def models(text):
    values = {}
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) == 2 and MODEL.fullmatch(fields[0]) and LABEL.fullmatch(fields[1]):
            values[fields[0]] = dict(id=fields[0], name=fields[1])
    return list(values.values())[:256]


def quotas(text):
    result = []
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) != 4:
            continue
        group, window, percent, reset = fields
        if (
            not LABEL.fullmatch(group)
            or not LABEL.fullmatch(window)
            or not re.fullmatch(r"\d{1,3}%", percent)
        ):
            continue
        remaining = int(percent[:-1])
        if remaining > 100:
            continue
        try:
            end = datetime.fromisoformat(reset) if reset else None
            if end and end.tzinfo is None:
                continue
            result.append(
                dict(
                    group=group, window=window, remaining=remaining, reset_at=end.timestamp() if end else None
                )
            )
        except (OverflowError, ValueError):
            continue
    return result[:32]


def version(binary, env):
    value = query(binary, "--version", env).strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", value):
        return None
    help_text = query(binary, "--help", env)
    options = set(re.findall(r"--[a-z-]+|stream-json", help_text))
    return value if REQUIRED <= options else None


def discover(settings):
    binary = shutil.which(settings.agy_binary) if settings.agy_binary else None
    current = version(binary, environment(DEFAULT)) if binary else None
    if not current:
        return dict(version=None, profiles=[])

    def inspect(name):
        try:
            env = environment(name)
        except Rejected:
            return None
        options = models(query(binary, "models", env))
        limits = quotas(query(binary, "usage", env)) if options else []
        return dict(name=name, models=options, quotas=limits)

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="agy-profile") as pool:
        entries = [item for item in pool.map(inspect, profiles(settings)) if item]
    return dict(version=current, profiles=entries)


def catalog(db):
    snapshot = db.get(WorkerSnapshot, 4)
    samples = snapshot.samples if snapshot else {}
    if not worker_harness(db)[0]:
        status = "offline"
    elif not snapshot:
        status = "unknown"
    elif not 0 <= time.time() - snapshot.observed_at < REFRESH * 2:
        status = "stale"
    elif any(p["models"] for p in samples["profiles"]):
        status = "ready"
    else:
        status = "unavailable"
    return dict(
        status=status,
        version=samples.get("version"),
        observed_at=snapshot.observed_at if snapshot else None,
        profiles=samples.get("profiles", []) if status in ("ready", "unavailable") else [],
    )


def require_model(sample, profile, model):
    if not any(
        p["name"] == profile and any(m["id"] == model for m in p["models"]) for p in sample["profiles"]
    ):
        raise Rejected(
            "Select a model listed for this Antigravity profile. Check worker availability and agy login"
        )


def preflight(settings, run):
    binary = shutil.which(settings.agy_binary) if settings.agy_binary else None
    if not binary or run.mgy_profile not in profiles(settings):
        raise Rejected("Install agy and check the selected profile with mgy list on the worker")
    env = environment(run.mgy_profile)
    current = version(binary, env)
    if not current or not (settings.agensh_root / "tasks/software_factory/assignment.py").is_file():
        raise Rejected("Check the Antigravity CLI version and FACTORY_AGENSH_ROOT on the worker")
    if not any(item["id"] == run.model for item in models(query(binary, "models", env))):
        raise Rejected(
            "Antigravity model unavailable. Check this profile's login and agy models on the worker"
        )
    return os.path.abspath(binary), env, "agy " + current


@contextmanager
def invocation(settings, run, row, prompt):
    """Start a new embedded server and one stdin turn, without exposing a task or profile in argv."""
    spec = row.agent_profile or {}
    if (
        not run
        or row.run_id != run.id
        or run.runtime != "antigravity"
        or run.harness != "antigravity"
        or spec.get("provider") != "antigravity"
        or spec.get("model") != run.model
        or spec.get("mgy_profile") != run.mgy_profile
        or spec.get("permissions") not in ("read-only", "workspace-write")
    ):
        raise Rejected("Inconsistent Antigravity assignment")
    binary, env, current = preflight(settings, run)
    if current != (run.preflight or {}).get("harness_version"):
        raise Rejected("Antigravity version changed. Create a new run")
    read_only = spec["permissions"] == "read-only"
    deny = ["mcp(*)", "read_url(*)", "execute_url(*)", "download_url(*)"]
    if read_only:
        deny.extend(["write_file(*)", "command(*)"])
    overrides = dict(
        toolPermission="request-review", allowNonWorkspaceAccess=False, permissions={"deny": deny}
    )
    command = [
        binary,
        "--no-server",
        "--mode",
        "plan" if read_only else "accept-edits",
        "--sandbox",
        "--disable-slash-commands",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--settings",
        json.dumps(overrides),
        "--model",
        run.model,
    ]
    with tempfile.TemporaryFile() as stream:
        message = dict(event="user", message=dict(content=prompt))
        stream.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        stream.seek(0)
        yield command, env, stream
