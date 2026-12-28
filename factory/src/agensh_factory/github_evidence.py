"""Conservative v1 gates. Keep observations scoped to the published head."""

from fnmatch import fnmatchcase

from .delivery import PROTECTED
from .domain import Rejected
from .git_read import commits, read
from .github_forge import SHA, RateLimited, number
from .gitops import git


def history(repo, base, head):
    """Every outgoing parent must trace back to this base, including side branches."""
    if not SHA.fullmatch(base) or not SHA.fullmatch(head):
        raise Rejected("GitHub requires SHA-1 commit identifiers")
    nodes = commits(repo, f"{head}\n^{base}\n".encode(), 0, 256)
    allowed = {base, *(node["sha"] for node in nodes)}
    if not 1 <= len(nodes) <= 256 or any(
        not node["parents"] or not set(node["parents"]) <= allowed for node in nodes
    ):
        raise Rejected("GitHub requires 1–256 commits descended only from the checked base")
    return nodes


def outgoing(repo, base, head):
    nodes = history(repo, base, head)
    raw = read(
        repo,
        "log",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "-m",
        "--format=%x00",
        "--name-only",
        "-z",
        f"{base}..{head}",
        "--",
        limit=4 * 1024 * 1024,
    ).decode("utf-8")
    paths = {path.removeprefix("\n") for path in raw.split("\0") if path}
    if len(paths) > 1000:
        raise Rejected("GitHub publication exceeds 1000 changed paths in history")
    return len(nodes), sorted(p for p in paths if any(fnmatchcase(p, pat) for pat in PROTECTED))


def verify_merge(repo, row, sha):
    evidence = git(repo, "show", "-s", "--format=%P%n%T", sha, "--").splitlines()
    if evidence != [f"{row.base_sha} {row.head_sha}", git(repo, "rev-parse", row.head_sha + "^{tree}")]:
        raise Rejected("GitHub merge does not match the exact base, head and tested tree. Reconcile manually")


def collection(repo, path, field=None, *, sha=None, params=None):
    """Read bounded pages. Partial or changing results never authorize acceptance."""
    items, seen = [], set()
    expected = None
    for page in range(1, 6):
        result = repo.get(path, params=dict(per_page=100, page=page, **(params or {})))
        if field:
            total = result.get("total_count") if isinstance(result, dict) else None
            if type(total) is not int or not 0 <= total <= 500 or expected not in (None, total):
                raise Rejected("Invalid or changing GitHub evidence count")
            expected = total
        if sha and result.get("sha") != sha:
            raise Rejected("GitHub reported statuses for a different commit")
        rows = result.get(field) if field else result
        if not isinstance(rows, list) or len(rows) > 100:
            raise Rejected("Invalid GitHub evidence page")
        for row in rows:
            key = row.get("id") if isinstance(row, dict) else None
            if not number(key) or key in seen:
                raise Rejected("Incomplete or changing GitHub evidence")
            items.append(row)
            seen.add(key)
        if len(rows) < 100 or len(items) == expected:
            if expected is not None and expected != len(items):
                raise Rejected("Incomplete GitHub results. Refresh the PR")
            return items
    raise Rejected("GitHub evidence exceeds the automatic review limit")


def checks(repo, sha, required):
    """Separate observations from policy. Unlisted job failures are advisory."""
    prefix = f"/commits/{sha}"
    runs = collection(repo, prefix + "/check-runs", "check_runs")
    statuses = collection(repo, prefix + "/status", "statuses", sha=sha)
    results = []
    for item in runs:
        if item.get("head_sha") != sha:
            raise Rejected("GitHub returned a check for a different revision")
        state = item.get("conclusion") if item.get("status") == "completed" else "pending"
        results.append((item.get("name"), state))
    results.extend((s.get("context"), s.get("state")) for s in statuses)
    if any(not isinstance(name, str) or not name for name, _ in results):
        raise Rejected("GitHub check name missing")
    passed = {name for name, state in results if state == "success"}
    # A passing check must not mask a second failing check or status with the same name.
    passed.difference_update(name for name, state in results if state != "success")
    missing = sorted(set(required) - passed)
    failed = [
        name for name, state in results if state not in (None, "pending", "success", "neutral", "skipped")
    ]
    pending = any(state in (None, "pending") for _, state in results)
    if not results:
        state = "unknown"
    elif failed:
        state = "failure"
    elif pending or not passed:
        state = "pending"
    else:
        state = "success"
    if not required:
        gate = "local"
    elif set(required).intersection(failed):
        gate = "failure"
    else:
        gate = "pending" if missing else "success"
    return dict(
        head_sha=sha,
        state=state,
        gate=gate,
        required=required,
        optional_failures=sum(name not in required for name in failed),
        total=len(results),
        passed=sum(s == "success" for _, s in results),
        missing=missing,
    )


def observe_checks(repo, sha, required):
    try:
        return checks(repo, sha, required)
    except RateLimited:
        raise
    except Rejected:
        # The Checks API may be unavailable even when the PR and reviews are readable.
        return dict(
            head_sha=sha,
            state="unavailable",
            gate="unavailable" if required else "local",
            required=required,
            missing=required,
            total=None,
            passed=None,
            optional_failures=None,
        )


def eligible(evidence, run, head):
    required = run.github_config["required_checks"]
    ci = evidence["checks"]
    reviews = evidence["reviews"]
    return (
        evidence["state"] == "merged"
        and number(evidence.get("merged_by"))
        and ci["head_sha"] == reviews["head_sha"] == head
        and reviews["state"] == "approved"
        and ci["required"] == required
        and ci["gate"] == ("success" if required else "local")
        and not ci["missing"]
    )


def reviews(repo, pull, sha):
    latest = {}
    for review in collection(repo, f"/pulls/{pull}/reviews"):
        state = review.get("state")
        if state in ("PENDING", "COMMENTED"):
            continue
        user = review.get("user") or {}
        if not number(user.get("id")) or state not in ("APPROVED", "DISMISSED", "CHANGES_REQUESTED"):
            raise Rejected("Cannot confirm GitHub reviewer identity or decision")
        latest[user["id"]] = review
    approvals = [
        r
        for key, r in latest.items()
        if key != repo.identity["user_id"]
        and r["state"] == "APPROVED"
        and r.get("commit_id") == sha
        and r["user"].get("type") == "User"
        and r.get("author_association") in ("OWNER", "MEMBER", "COLLABORATOR")
    ]
    if any(r["state"] == "CHANGES_REQUESTED" for r in latest.values()):
        state = "changes_requested"
    else:
        state = "approved" if approvals else "pending"
    return dict(
        head_sha=sha,
        state=state,
        review_id=approvals[-1]["id"] if approvals else None,
        reviewer_id=approvals[-1]["user"]["id"] if approvals else None,
    )
