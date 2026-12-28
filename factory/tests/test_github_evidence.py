"""Neither a green subset nor a review of an ancestor can accept a GitHub PR."""

from types import SimpleNamespace

import pytest

from agensh_factory.domain import Rejected
from agensh_factory.github_evidence import checks, observe_checks, reviews, verify_merge
from agensh_factory.gitops import git, resolve

HEAD = "1" * 40
PASS = dict(id=12, status="completed", conclusion="success", name="unit", head_sha=HEAD)
APPROVAL = dict(
    id=100,
    state="APPROVED",
    commit_id=HEAD,
    author_association="MEMBER",
    user=dict(id=11, login="peer", type="User"),
)


class Observations:
    identity = {"user_id": 7}

    def __init__(self, jobs=(), statuses=(), votes=()):
        self.jobs, self.statuses, self.votes = list(jobs), list(statuses), list(votes)

    def get(self, path, params):
        assert params["per_page"] == 100
        if path == "/commits/" + HEAD + "/check-runs":
            return dict(total_count=len(self.jobs), check_runs=self.jobs)
        if path == "/commits/" + HEAD + "/status":
            return dict(total_count=len(self.statuses), statuses=self.statuses, sha=HEAD)
        assert path == "/pulls/3/reviews"
        return self.votes


def test_requires_complete_success_on_exact_verified_head():
    assert checks(Observations(), HEAD, [])["state"] == "unknown"
    assert checks(Observations([PASS]), HEAD, ["unit", "lint"])["gate"] == "pending"
    assert checks(Observations([PASS]), HEAD, ["unit"])["state"] == "success"
    status = dict(id=3, context="lint", state="success")
    assert checks(Observations([PASS], [status]), HEAD, ["unit", "lint"])["state"] == "success"
    for update in (
        dict(status="in_progress"),
        dict(conclusion="failure"),
        dict(conclusion="cancelled"),
        dict(conclusion=None),
    ):
        assert checks(Observations([{**PASS, **update}]), HEAD, [])["state"] != "success"
    assert (
        checks(Observations([PASS], [{**status, "state": "failure"}]), HEAD, ["unit"])["state"] == "failure"
    )
    with pytest.raises(Rejected):
        checks(Observations([{**PASS, "head_sha": "2" * 40}]), HEAD, [])


def test_only_named_checks_can_block_local_ci_and_duplicates_cannot_mask_failure():
    optional = dict(id=19, context="preview", state="failure")
    result = checks(Observations([PASS], [optional]), HEAD, ["unit"])
    assert result["state"] == "failure" and result["gate"] == "success"
    assert result["optional_failures"] == 1 and result["missing"] == []
    assert checks(Observations([], [optional]), HEAD, [])["gate"] == "local"
    assert checks(Observations(), HEAD, [])["gate"] == "local"
    assert checks(Observations(), HEAD, ["unit"])["gate"] == "pending"
    for state in ("failure", "pending", "neutral", "skipped", "cancelled"):
        duplicate = {**PASS, "id": 14, "conclusion": state}
        assert checks(Observations([PASS, duplicate]), HEAD, ["unit"])["gate"] != "success"
    assert (
        checks(Observations([PASS], [{**optional, "context": "unit"}]), HEAD, ["unit"])["gate"] == "failure"
    )


@pytest.mark.parametrize("issue", [None, "failure", "missing", "duplicate", "total", "sha"])
def test_required_check_includes_every_consistent_page(issue):
    class Pages(Observations):
        def get(self, path, params):
            if path.endswith("/status"):
                statuses = super().get(path, params)
                return {**statuses, "sha": "f" * 40} if issue == "sha" else statuses
            if params["page"] == 1:
                rows = [{**PASS, "id": key} for key in range(1, 101)]
                return dict(total_count=102 if issue == "total" else 101, check_runs=rows)
            tail = [{**PASS, "id": 1 if issue == "duplicate" else 101}]
            if issue == "failure":
                tail[0]["conclusion"] = "failure"
            return dict(total_count=101, check_runs=[] if issue == "missing" else tail)

    observed = observe_checks(Pages(), HEAD, ["unit"])
    if issue in (None, "failure"):
        assert observed["total"] == 101
        assert observed["gate"] == ("failure" if issue else "success")
        return
    assert observed["gate"] == "unavailable" and observed["missing"] == ["unit"]
    assert observed["total"] is None and observed["passed"] is None
    optional = observe_checks(Pages(), HEAD, [])
    assert optional["gate"] == "local" and optional["state"] == "unavailable"


def test_manual_github_delivery_checks_exact_local_receipts():
    from pathlib import Path

    from agensh_factory.delivery import gates
    from agensh_factory.forge_policy import BASE
    from agensh_factory.forge_policy import HEAD as HEAD_GATE

    settings = SimpleNamespace(agensh_root=Path(__file__).resolve().parents[2])
    command, image, base = ["python3", "-V"], "sha256:" + "f" * 64, "b" * 40
    run = SimpleNamespace(
        workflow="manual", delivery="github", checks=[command], preflight=dict(docker=dict(ci_image_id=image))
    )
    ok = dict(source="docker", command=command, image_id=image, head_sha=HEAD, exit_code=0)
    ticket = SimpleNamespace(base_sha=base, head_sha=HEAD, base_checks=[{**ok, "head_sha": base}])
    assert gates(settings, ticket, run, [ok]) == {BASE: "success", HEAD_GATE: "success"}
    for bad in (
        {"source": "host"},
        {"image_id": "another"},
        {"head_sha": base},
        {"exit_code": False},
        {"command": ["other"]},
        {"exit_code": 1},
    ):
        assert gates(settings, ticket, run, [{**ok, **bad}])[HEAD_GATE] != "success"
    ticket.base_checks = [ok]
    assert gates(settings, ticket, run, [ok])[BASE] != "success"


def test_reviews_pin_identity_and_revision():
    def observe(*votes):
        return reviews(Observations(votes=votes), 3, HEAD)["state"]

    assert observe() == "pending"
    assert observe(APPROVAL) == "approved"
    for update in (
        dict(commit_id="2" * 40),
        dict(user=dict(id=7, login="worker", type="User")),
        dict(author_association="NONE"),
        dict(user=dict(id=1, login="bot", type="Bot")),
        dict(state="DISMISSED"),
        dict(state="CHANGES_REQUESTED"),
    ):
        assert observe({**APPROVAL, **update}) != "approved"
    assert observe(APPROVAL, {**APPROVAL, "id": 101, "state": "DISMISSED"}) != "approved"
    assert observe(APPROVAL, {**APPROVAL, "id": 101, "state": "COMMENTED"}) == "approved"
    assert (
        observe(
            APPROVAL,
            {**APPROVAL, "id": 101, "state": "CHANGES_REQUESTED", "user": {"id": 22, "type": "User"}},
        )
        != "approved"
    )


def test_merge_needs_exact_parent_order_and_tree(repository):
    base = resolve(repository, "HEAD")
    (repository / "edit").write_text("first")
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "head")
    head = resolve(repository, "HEAD")
    git(repository, "commit", "-qm", "additional", "--allow-empty")
    later = resolve(repository, "HEAD")
    row = SimpleNamespace(base_sha=base, head_sha=head)

    def result(tree, *parents):
        return git(
            repository,
            "commit-tree",
            tree + "^{tree}",
            *(opt for parent in parents for opt in ("-p", parent)),
            "-m",
            "merge",
        )

    good = result(head, base, head)
    verify_merge(repository, row, good)
    for bad in (
        result(head, head, base),
        result(head, base, later),
        result(head, base),
        result(base, base, head),
        head,
    ):
        with pytest.raises(Rejected):
            verify_merge(repository, row, bad)


def test_protected_files_in_repaired_history_are_not_hidden(repository):
    from agensh_factory.github_evidence import outgoing

    base = resolve(repository, "HEAD")
    (repository / "AGENTS.md").write_text("transient")
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "intermediate")
    (repository / "AGENTS.md").unlink()
    (repository / "clean.txt").write_text("fixed")
    git(repository, "add", ".")
    git(repository, "commit", "-qm", "fixed")
    assert outgoing(repository, base, resolve(repository, "HEAD")) == (2, ["AGENTS.md"])
    git(repository, "checkout", "--orphan", "other")
    git(repository, "commit", "-qm", "unrelated")
    git(repository, "checkout", "main")
    git(repository, "merge", "--allow-unrelated-histories", "-qm", "invalid side parent", "other")
    with pytest.raises(Rejected):
        outgoing(repository, base, resolve(repository, "HEAD"))
