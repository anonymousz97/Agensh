"""Optional checks on the exact assignment base, before launching a metered session."""

from pathlib import Path
from tempfile import TemporaryDirectory

from . import isolated_ci, preparation
from .domain import audit
from .gitops import export_branch, git, resolve, safe_check
from .models import PR_DELIVERIES


def observed(db, row, status):
    audit(
        db,
        row.project_id,
        "optimization.baseline",
        "runner",
        {"status": status, "run_id": row.run_id, "base_sha": row.base_sha, "generation": row.generation},
        row.id,
    )


def check(runner, run, row, project, path, branch, base):
    checks = run.checks if run else project.checks
    if not checks:
        raise ValueError("No baseline commands configured")
    isolated = run and run.delivery in PR_DELIVERIES
    with TemporaryDirectory(prefix="baseline-", dir=path.parent) as temp:
        checkout = Path(temp) / "tree"
        # Never pass the PR commands to the host. Local checks get a separate copy
        # so even ignored build output cannot affect the subsequent agent checkout.
        if not isolated and export_branch(path, branch, checkout, revision=base) != base:
            raise ValueError("Baseline checkout changed before verification")
        if not isolated:
            preparation.prepare(runner, run, row, project, checkout, baseline=True)
        for index, command in enumerate(checks):
            phase = f"baseline-{index}"
            safe_check(command)
            if isolated:

                def supervise(args, stream, name=phase):
                    return runner.process(row.id, args, path, name, row.generation, archive=stream)

                code, _ = isolated_ci.execute(supervise, run, row, path, base, command, phase)
            else:
                code, _ = runner.process(row.id, command, checkout, phase, row.generation)
            if code:
                raise ValueError(f"Check {index + 1} failed (exit {code}). Inspect private {phase}.log")
        if not isolated and (resolve(checkout, "HEAD") != base or git(checkout, "status", "--porcelain")):
            raise ValueError("Baseline checks changed the checkout")
