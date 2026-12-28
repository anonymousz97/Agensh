"""Select local feedback checks for Agensh. Never issues Factory delivery receipts."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKS = ("programbench", "deepswe", "software_project_example", "software_factory")
CHECKS = {
    "diff": [["git", "diff", "--check"]],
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


def select(paths):
    groups = {"diff"}
    for path in paths:
        if path == "README.md" or (path.startswith("docs/") and path.endswith(".md")):
            continue
        if path in {
            "core/scripts/affected_checks.py",
            "core/scripts/test_affected_checks.py",
        }:
            groups.add("planner")
        elif path in {"skills/README.md", "skills/infra/cli.py"} or path.startswith(
            "skills/tests/"
        ):
            groups.add("skills")
        elif path.startswith(("core/mini-router/src/", "core/mini-router/tests/")):
            groups.add("router")
        elif path.startswith(("factory/web/src/", "factory/web/e2e/")):
            groups.add("web")
        elif path.startswith("factory/"):
            groups.add("factory")
        else:
            # Unknown or shared inputs can affect every component.
            groups.update(CHECKS)
    if "factory" in groups:
        groups.discard("web")  # acceptance includes e2e
    return [name for name in CHECKS if name in groups]


def plan(root, base, head="HEAD"):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    def revision(ref):
        return (
            git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
            .decode()
            .strip()
        )

    start, end = revision(base), revision(head)
    raw = git(
        "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", start, end, "--"
    )
    groups = select(p.decode(errors="surrogateescape") for p in raw.split(b"\0") if p)
    commands = [cmd for group in groups for cmd in CHECKS[group]]
    commands[0] = [*commands[0], start, end, "--"]
    return {"base": start, "head": end, "groups": groups, "commands": commands}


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
            for command in report["commands"]:
                head = (
                    subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT)
                    .decode()
                    .strip()
                )
                if head != report["head"] or subprocess.check_output(
                    ["git", "status", "--porcelain", "--untracked-files=normal"],
                    cwd=ROOT,
                ):
                    parser.error("Expected a clean checkout at the planned HEAD")
                subprocess.run(command, cwd=ROOT, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
