"""Regression probes from the source assessment, including the team defaults."""

import pytest


@pytest.fixture
def skills(monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from skills.library import ci_gate, peer_review

    return ci_gate, peer_review


def test_health_unknown_missing_outdated_failed_and_lift(skills):
    ci, _ = skills
    gate = ci.HealthGate(strict=True)
    pull = {"title": "[fix-main] pretend repair", "base": {"sha": "head"}}
    assert gate.pr_status(pull)[0] == "pending"
    for state in (None, "pending", "failure", "error", "success"):
        gate.observe(state, "head", 0)
        assert gate.pr_status(pull)[0] == (
            "success" if state == "success" else "failure" if state in ("failure", "error") else "pending"
        )
    assert gate.pr_status({"base": {"sha": "new"}})[0] == "pending"
    gate.observe(None, "new", 10)
    assert gate.pr_status(pull)[0] == "pending"
    gate.observe("failure", "head", 0)
    assert "lift" not in gate.observe("failure", "head", 36000)
    assert gate.pr_status(pull)[0] == "failure"
    with pytest.raises(ValueError):
        ci.render_workflow([], ["true"], strict=True)
    with pytest.raises(ValueError):
        ci.render_workflow(["true"], [" "], strict=True)
    legacy = ci.HealthGate()
    assert legacy.pr_status({})[0] == "success"
    legacy.observe("failure", "head", 0)
    assert "lift" in legacy.observe("failure", "head", 4000)
    assert legacy.pr_status({})[0] == "success"
    assert "no checks declared" in ci.render_workflow([], [])


def test_review_requires_latest_authorized_commit_including_protected_paths(skills):
    _, peer = skills
    event = dict(id=1, user={"login": "peer"}, state="APPROVED", commit_id="new")

    def status(*reviews, **kw):
        return peer.review_status(
            ["ci/policy.py"],
            reviews,
            "author",
            ["**"],
            head="new",
            reviewers={"owner", "peer", "author"},
            **kw,
        )[0]

    assert status(event) == "success"
    for edit in (
        {"stale": True},
        {"dismissed": True},
        {"commit_id": "old"},
        {"user": {"login": "author"}},
        {"user": {"login": "guest"}},
        {"commit_id": None},
    ):
        assert status({**event, **edit}) == "pending"
    assert status(event, dict(event, id=2, state="REQUEST_CHANGES")) == "pending"
    assert status(event, protected=["ci/**"], owner="owner") == "pending"
    assert status(dict(event, user={"login": "owner"}), protected=["ci/**"], owner="owner") == "success"
    assert peer.review_status(["a"], [dict(event, commit_id="old")], "author", ["**"])[0] == "success"


def test_check_set_must_be_complete_and_match_commands_and_sha(skills):
    from skills.library.revision_gate import check_result

    cmd = [["pytest"], ["lint"]]
    result = [{"head_sha": "head", "exit_code": 0, "command": c} for c in cmd]
    assert check_result(cmd, result, "head") == "success"
    assert check_result(cmd, result, "new") == "pending"
    assert check_result(cmd, result[:1], "head") == "pending"
    assert check_result(cmd, result[::-1], "head") == "pending"
    assert check_result([], [], "head") == "pending"
    assert check_result(cmd, [result[0], {**result[1], "exit_code": False}], "head") == "pending"
    assert check_result(cmd, [result[0], {**result[1], "exit_code": 1}], "head") == "failure"
