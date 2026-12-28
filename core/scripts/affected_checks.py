"""Select local feedback checks for Agensh. Never issues Factory delivery receipts."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = 1
DIFF = (
    "diff",
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--no-renames",
    "--ignore-submodules=none",
)
PACKS = ("programbench", "deepswe", "software_project_example", "software_factory")
CHECKS = {
    "diff": [["git", *DIFF, "--check"]],
    "planner": [
        [
            "python3",
            "-m",
            "unittest",
            "discover",
            "-s",
            "core/scripts",
            "-p",
            "test_affected_checks.py",
        ]
    ],
    "skills": [
        *[
            [
                "python3",
                "-m",
                "skills",
                "check",
                "--skill-config",
                f"tasks/{pack}/skill_pack.py",
            ]
            for pack in PACKS
        ],
        [
            "python3",
            "-m",
            "unittest",
            "discover",
            "-s",
            "skills/tests",
            "-p",
            "test_*.py",
        ],
    ],
    "router": [
        ["npm", "--prefix", "core/mini-router", "run", "build"],
        ["node", "--test", "core/mini-router/tests/external-dispatch.mjs"],
    ],
    "web": [["make", "-C", "factory", "e2e"]],
    "factory": [["make", "-C", "factory", "acceptance"]],
}


def reason(path):
    parts = path.split("/")
    if (
        not path.isprintable()
        or "\\" in path
        or any(part in ("", ".", "..") for part in parts)
    ):
        return "special"
    if parts[-1] in ("AGENTS.md", "CODEOWNERS", ".gitmodules") or parts[0] in (
        ".github",
        ".gitea",
    ):
        return "protected"
    if path == "README.md" or (path.startswith("docs/") and path.endswith(".md")):
        return "docs"
    if path in (
        "core/scripts/affected_checks.py",
        "core/scripts/test_affected_checks.py",
    ):
        return "planner"
    if path in ("skills/README.md", "skills/infra/cli.py") or path.startswith(
        "skills/tests/"
    ):
        return "skills"
    if path.startswith(("core/mini-router/src/", "core/mini-router/tests/")):
        return "router"
    if path.startswith(("factory/web/src/", "factory/web/e2e/")):
        return "web"
    if path.startswith("factory/"):
        return "factory"
    return "shared_or_unknown"


def selection(reasons):
    full = bool(reasons - CHECKS.keys() - {"docs"})
    groups = set(CHECKS) if full else {"diff"} | reasons
    if "factory" in groups:
        groups.discard("web")  # acceptance includes e2e
    return {
        "version": VERSION,
        "mode": "full" if full else "targeted" if reasons else "unchanged",
        "groups": [name for name in CHECKS if name in groups],
        "reasons": sorted(reasons),
    }


def select(paths):
    return selection({reason(path) for path in paths})["groups"]


def summarize(raw, *, descendant):
    """Consume Git --raw -z --no-renames bytes. No paths or patch text leave this function."""
    fields = raw.split(b"\0")
    if fields.pop() or len(fields) % 2:
        raise ValueError("Incomplete Git change list")
    count = len(fields) // 2
    deleted = 0
    reasons = set() if descendant else {"non_descendant"}
    if count > 1000:
        reasons.add("large_diff")
    for i in range(0, len(fields), 2):
        old, new, _, _, status = fields[i].split()
        if status == b"D":
            deleted += 1
            reasons.add("deleted")
        if (old, new, status) not in (
            (b":100644", b"100644", b"M"),
            (b":000000", b"100644", b"A"),
            (b":100644", b"000000", b"D"),
        ):
            reasons.add("special")
        reasons.add(reason(fields[i + 1].decode(errors="surrogateescape")))
    return {**selection(reasons), "changed_paths": count, "deleted_paths": deleted}


def git(root, *args):
    return subprocess.check_output(
        ["git", "-c", "core.fsmonitor=false", *args],
        cwd=root,
        env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"},
    )


def plan(root, base, head="HEAD"):
    def revision(ref):
        if not ref or ref.startswith("-") or any(c in ref for c in "\0\n\r"):
            raise ValueError("Expected a Git revision")
        return (
            git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
            .decode()
            .strip()
        )

    start, end = revision(base), revision(head)
    raw = git(root, *DIFF, "--raw", "-z", start, end, "--")
    try:
        git(root, "merge-base", "--is-ancestor", start, end)
        descendant = True
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        descendant = False
    summary = summarize(raw, descendant=descendant)
    commands = [cmd for group in summary["groups"] for cmd in CHECKS[group]]
    commands[0] = [*commands[0], start, end, "--"]
    return {"base": start, "head": end, **summary, "commands": commands}


def clean(root, head):
    return git(root, "rev-parse", "HEAD").decode().strip() == head and not git(
        root,
        "status",
        "--porcelain",
        "--ignore-submodules=none",
        "--untracked-files=normal",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="Base commit")
    parser.add_argument(
        "--head", default="HEAD", help="Candidate commit (default HEAD)"
    )
    parser.add_argument(
        "--run", action="store_true", help="Execute on a clean, trusted checkout"
    )
    args = parser.parse_args()
    try:
        report = plan(ROOT, args.base, args.head)
        print(json.dumps(report, indent=2), flush=True)
        if args.run:
            if not clean(ROOT, report["head"]):
                parser.error("Expected a clean checkout at the planned HEAD")
            for command in report["commands"]:
                subprocess.run(
                    command,
                    cwd=ROOT,
                    check=True,
                    env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"},
                )
                if not clean(ROOT, report["head"]):
                    parser.error("Expected a clean checkout at the planned HEAD")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
