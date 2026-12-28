"""Worker-only Agensh feedback. Never issue receipts or add commands to the policy."""

import logging
import time

from .acp_runtime import load_core
from .db import write
from .git_read import SHA, bounded, read
from .models import PR_DELIVERIES

MARKERS = {
    "core/mini-router/package.json",
    "factory/pyproject.toml",
    "skills/infra/cli.py",
    "tasks/software_factory/skill_pack.py",
}


def supported(path, base):
    # Test shape on the base, never the project name or files supplied by the candidate.
    data = read(path, "ls-tree", "-z", base, "--", *sorted(MARKERS), limit=2048, timeout=2)
    return {
        item.partition(b"\t")[2].decode() for item in data.split(b"\0") if item.startswith(b"100644 blob ")
    } == MARKERS


def priority(planner, groups, commands):
    # Unknown argv can prepare a later check. Move no check across such a dependency.
    known = {
        tuple(argv): group for group, checks in planner.CHECKS.items() if group != "diff" for argv in checks
    }
    mapped = [known.get(tuple(command)) for command in commands]
    if None in mapped:
        return "custom", []
    numbers = [i for i, group in enumerate(mapped, 1) if group in groups]
    return ("priority" if numbers else "unmatched"), numbers


def observe(settings, project, run, row, path, base, head, checkout):
    policy = run or project
    if not policy.affected_ci or (row.flow or {}).get("kind") == "checkpoint":
        return None
    report = dict(
        base_sha=base,
        head_sha=head,
        generation=row.generation,
        observed_at=time.time(),
        mode="unavailable",
        groups=[],
        reasons=["checkout"],
        changed_paths=None,
        deleted_paths=None,
        diff_check="unknown",
        order_reason="configured",
        prioritized=[],
        results=[],
    )
    if (
        checkout.get("sha") != head
        or checkout.get("branch") != "factory/" + row.id
        or not SHA.fullmatch(base)
        or not SHA.fullmatch(head)
    ):
        return report
    try:
        if not supported(path, base):
            return {**report, "mode": "unsupported", "reasons": ["repository"]}
        expected = f"# branch.oid {head}\0# branch.head factory/{row.id}\0".encode()
        state = read(
            path,
            "status",
            "--porcelain=v2",
            "--branch",
            "-z",
            "--no-ahead-behind",
            "--untracked-files=normal",
            "--ignore-submodules=all",
            limit=4096,
            timeout=2,
        )
        if state != expected:
            return report
        # The installation owns this module. Never import a file from the attempt or source repo.
        root = settings.agensh_root.resolve()
        selector = (root / "core/scripts/affected_checks.py").resolve()
        if not selector.is_relative_to(root) or selector.is_relative_to(settings.data.resolve()):
            return {**report, "reasons": ["planner_unavailable"]}
        planner = load_core(settings.agensh_root, "factory_affected", "core/scripts/affected_checks.py")
        if getattr(planner, "VERSION", None) != 1:
            return {**report, "reasons": ["planner_unavailable"]}
        raw = read(path, *planner.DIFF, "--raw", "-z", base, head, "--", timeout=2)
        _, _, status = bounded(path, "merge-base", "--is-ancestor", base, head, limit=100, timeout=2)
        if status not in (0, 1):
            return {**report, "reasons": ["git"]}
        selection = planner.summarize(raw, descendant=status == 0)
        if selection["mode"] == "unchanged":
            return {**report, **selection, "diff_check": "not_run"}
        # Discard output entirely. It can contain private filenames or patch text.
        _, _, status = bounded(path, *planner.DIFF, "--check", base, head, "--", limit=65536, timeout=2)
        if status not in (0, 2):
            return {**report, "reasons": ["git"]}
        if run and run.delivery in PR_DELIVERIES:
            report["order_reason"] = "isolated"
        elif selection["mode"] == "targeted":
            report["order_reason"], report["prioritized"] = priority(
                planner, selection["groups"], policy.checks
            )
        return {**report, **selection, "diff_check": "passed" if status == 0 else "failed"}
    except Exception as error:
        # Contain errors from the optional installed selector and bounded Git reads.
        # Lease renewal, cancellation and durable writes stay outside this boundary.
        logging.warning("Affected CI unavailable (%s). Keeping configured order", type(error).__name__)
        return {**report, "reasons": ["unavailable"]}


def record(runner, row, number, code):
    """Record only the number and exit code, while the remaining suite is still running."""
    with write(runner.sessions) as db:
        active, _ = runner.assignment(db, row.id, row.generation)
        report = active.affected_ci
        active.affected_ci = {**report, "results": [*report["results"], dict(number=number, exit_code=code)]}


def view(row):
    report = row.affected_ci
    if report is None:
        return None
    checkout = {} if row.head_sha else (row.checkout or {})
    if (
        report.get("generation") != row.generation
        or report.get("base_sha") != row.base_sha
        or (row.head_sha and report.get("head_sha") != row.head_sha)
        or (checkout.get("sha") and checkout["sha"] != report.get("head_sha"))
        or (checkout.get("branch") and checkout["branch"] != "factory/" + row.id)
    ):
        return {"mode": "stale"}
    return report
