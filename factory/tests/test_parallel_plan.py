"""Independent work may overlap, but nothing is published until the owner accepts the whole DAG."""

import pytest
from sqlalchemy import select
from test_plans import project_path, proposed
from test_revision import candidate
from test_runs import action, latest
from test_verification import implement, verify
from test_verification import worker as worker

from agensh_factory import continuations, verification
from agensh_factory.domain import Rejected
from agensh_factory.gitops import git, mirror_path, resolve
from agensh_factory.models import Attempt, Project, Run, Task, WorkPlan
from agensh_factory.plans import advance
from agensh_factory.runs import reconcile
from agensh_factory.scheduler import Admission


def parallel(client, project, worker, *, leaves=0):
    run, url, body = proposed(client, project, workflow="parallel", workers=2)
    with worker.sessions.begin() as db:
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        db.get(Attempt, body["proposal_id"]).base_sha = resolve(mirror, "main")
    if leaves:
        body["steps"] = [dict(body["steps"][0], title=f"Independent step {i}") for i in range(leaves)]
        if leaves > 1:
            assert client.post(url + "/approve", json=body).status_code == 409
            assert len(client.get(url).json()["items"]) == 1
            body["combine_leaves"] = True
    result = client.post(url + "/approve", json=body).raise_for_status().json()
    assert result["workflow"] == "parallel"
    replay = client.post(url + "/approve", json=body).raise_for_status().json()
    assert [step["id"] for step in replay["items"]] == [step["id"] for step in result["items"]]
    return run, url, result, mirror


def roots(worker, *, conflict=False):
    with worker.sessions.begin() as db:
        a, b = Admission(db, 2).next(), Admission(db, 2).next()
        assert a and b and a.slot != b.slot and not (a.flow or b.flow)
        assert not Admission(db, 2).next()
        for row in (b, a):
            n = db.get(Task, row.task_id).plan_step
            row.native_session = "developer-" + row.id
            candidate(db, worker.settings, row, f"line {n}\n", "both.txt" if conflict else f"file-{n}.txt")
            verification.publish(worker, db, row, db.get(Project, row.project_id), db.get(Run, row.run_id))
            db.flush()
            assert row.status == "tested"
        assert a.base_sha == b.base_sha
        first = verify(db, worker)
        assert first.status == "staged"
        advance(db, worker.settings)
        db.flush()
        assert len(list(db.scalars(select(Attempt.id).where(Attempt.status == "queued")))) == 1
        second = verify(db, worker)
        assert second.status == "staged"
        advance(db, worker.settings)
        db.flush()
        advance(db, worker.settings)
        db.flush()
        [join] = db.scalars(select(Attempt).where(Attempt.status == "queued"))
        by_step = sorted((first, second), key=lambda row: db.get(Task, row.task_id).plan_step)
        assert join.flow["kind"] == "stage"
        assert [join.flow["source_id"], join.flow["incoming"][0]["source_id"]] == [r.id for r in by_step]
        return join.id, by_step


@pytest.mark.parametrize("leaves", [0, 2])
def test_two_concurrent_roots_and_single_checked_tip(client, project, worker, repository, leaves):
    _, url, plan, mirror = parallel(client, project, worker, leaves=leaves)
    assert [s["status"] for s in plan["items"][1:]] == ["assigned", "assigned", "backlog"]
    join, parents = roots(worker)
    attempts = project_path(project) + "/attempts/"
    base = resolve(mirror, "main")
    for parent in parents:
        assert git(mirror, "rev-parse", parent.head_sha + "^") == base
        decision = dict(head_sha=parent.head_sha, reason="Partial work must remain staged")
        assert client.post(attempts + parent.id + "/accept", json=decision).status_code == 409
    with worker.sessions.begin() as db:
        dev = implement(db, worker)
        assert dev.id == join
        if leaves:
            assert db.get(Task, dev.task_id).agent == {"role": "developer", "kind": "review"}
        qa = verify(db, worker)
        assert qa.status == "review"
        assert qa.head_sha == dev.head_sha
        for n, parent in enumerate(parents, 1):
            assert git(mirror, "merge-base", parent.head_sha, qa.head_sha) == parent.head_sha
            assert git(mirror, "show", f"{qa.head_sha}:file-{n}.txt") == f"line {n}"
    assert resolve(mirror, "main") == base
    assert client.get(attempts + qa.id).json()["integrated_review"]
    decision = dict(head_sha=qa.head_sha, reason="All branches covered")
    accepted = client.post(attempts + qa.id + "/accept", json=decision).raise_for_status().json()
    assert accepted["review"]["integration_id"] == qa.id
    result = client.get(url).json()
    assert result["state"] == "completed"
    assert [s["status"] for s in result["items"][1:]] == ["done"] * 3
    assert resolve(mirror, "main") == qa.head_sha
    assert resolve(repository, "main") == base


def test_stopped_local_run_keeps_final_review_visible_and_accepts_the_pinned_tip(
    client, project, worker, repository
):
    run, url, plan, mirror = parallel(client, project, worker)
    roots(worker)
    base = resolve(repository, "main")
    with worker.sessions.begin() as db:
        implement(db, worker)
        final = verify(db, worker)
        assert final.status == "review"
    action(client, project, latest(client, project, run), "stop").raise_for_status()
    with worker.sessions.begin() as db:
        reconcile(db, worker.settings)
        assert db.get(Run, run["id"]).state == "stopped"
        # A newer page of historical plans must not bury an actionable local review.
        db.add_all(
            WorkPlan(
                project_id=project["id"],
                run_id=run["id"],
                goal="Archived plan",
                state="discarded",
                request_key=f"archived-{n}",
                created_by="operator",
            )
            for n in range(100)
        )
    root = project_path(project)
    listed = client.get(root + "/plans").raise_for_status().json()
    assert len(listed) == 100 and listed[0]["id"] == plan["id"]
    assert listed[0]["delivery"] == "local" and listed[0]["run_state"] == "stopped"
    assert listed[0]["ready_for_review"] == 1 and listed[0]["staged"] == 2
    accept = root + "/attempts/" + final.id + "/accept"
    assert client.post(accept, json=dict(head_sha=base, reason="Wrong revision")).status_code == 409
    assert resolve(mirror, "main") == base
    client.post(
        accept, json=dict(head_sha=final.head_sha, reason="Reviewed complete delivery")
    ).raise_for_status()
    assert client.get(url).json()["state"] == "completed"
    assert resolve(mirror, "main") == final.head_sha and resolve(repository, "main") == base
    assert latest(client, project, run)["state"] == "stopped"


@pytest.mark.parametrize("leaves", [1, 20])
def test_derived_join_is_only_created_for_multiple_sinks(client, project, worker, leaves):
    _, _, plan, _ = parallel(client, project, worker, leaves=leaves)
    assert len(plan["steps"]) == leaves + (leaves > 1)
    if leaves > 1:
        assert plan["steps"][-1]["depends_on"] == list(range(1, leaves + 1))
    assert sum(s["status"] == "assigned" for s in plan["items"][1:]) == leaves


@pytest.mark.parametrize(
    "change", ["dropped", "duplicated", "swapped", "drift", "checks", "author", "missing_session"]
)
def test_all_inputs_are_revalidated_before_an_agent_can_run(client, project, worker, change):
    run, _, _, mirror = parallel(client, project, worker)
    join, parents = roots(worker)
    with worker.sessions.begin() as db:
        row = db.get(Attempt, join)
        task = db.get(Task, row.task_id)
        repo = db.get(Project, project["id"])
        local = db.get(Run, run["id"])

        def check(flow):
            return continuations.source_for(db, worker.settings, repo, task, local, flow)

        assert check(row.flow).id == parents[0].id
        flow = dict(row.flow)
        if change == "dropped":
            del flow["incoming"]
        elif change == "duplicated":
            flow["incoming"] *= 2
        elif change == "swapped":
            flow["incoming"][0]["source_id"] = parents[0].id
        elif change == "drift":
            git(mirror, "update-ref", "refs/heads/" + parents[1].branch, parents[1].base_sha)
        elif change == "checks":
            db.get(Attempt, parents[1].id).checks = []
        elif change == "missing_session":
            db.get(Attempt, parents[1].flow["source_id"]).native_session = None
        else:
            db.get(Attempt, parents[1].flow["source_id"]).status = "failed"
        with pytest.raises(Rejected):
            check(flow)


def test_read_only_join_persists_the_conflict_before_failing(client, project, worker):
    from agensh_factory.models import Conflict, Event

    _, _, _, mirror = parallel(client, project, worker)
    key, parents = roots(worker, conflict=True)
    with worker.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row.id == key
        row.agent_profile = {**row.agent_profile, "permissions": "read-only"}
        worker.generations[key] = row.generation
    worker.execute(key)
    with worker.sessions() as db:
        row = db.get(Attempt, key)
        assert row.status == "failed" and "writable integration" in row.error
        assert row.native_session is None
        issue = db.scalars(select(Conflict)).one()
        assert issue.status == "confirmed" and issue.files == ["both.txt"]
        event = db.scalars(select(Event).where(Event.attempt_id == key, Event.kind == "plan.conflict")).one()
        assert event.detail["id"] == issue.id and event.detail["inputs"] == [p.head_sha for p in parents]
        assert resolve(mirror, "main") == parents[0].base_sha


def test_conflicted_tips_never_publish_markers_or_drop_a_parent(client, project, worker):
    from agensh_factory import parallel as joins
    from agensh_factory.gitops import workspace

    _, _, _, mirror = parallel(client, project, worker)
    key, _ = roots(worker, conflict=True)
    with worker.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row.id == key
        issues = []
        checkout, base, branch = workspace(
            worker.settings, db.get(Project, row.project_id), row, conflicts=issues
        )
        [issue] = issues
        joins.record(db, row, issue)
        joins.record(db, row, issue)
        assert issue.paths == (b"both.txt",) and len(issue.parents) == 2
        assert not joins.needs_answer(checkout, issue, [])
        joins.prepare(checkout, issue)
        assert "<<<<<<<" in (checkout / "both.txt").read_text()
        git(checkout, "add", "--all")
        assert not joins.complete(checkout, branch, issue)
        assert resolve(checkout, "HEAD") == issue.parents[0]
        (checkout / "both.txt").write_text("line 1\n=======\nline 2\n")
        git(checkout, "add", "--all")
        assert not joins.complete(checkout, branch, issue)
        (checkout / "both.txt").write_text("line 1\nline 2\n")
        git(checkout, "add", "--all")
        assert joins.complete(checkout, branch, issue)
        assert git(checkout, "show", "-s", "--format=%P", "HEAD").split() == list(issue.parents)
        assert git(checkout, "show", "HEAD:both.txt") == "line 1\nline 2"
        assert resolve(mirror, "main") == base
        assert not git(mirror, "branch", "--list", branch)
        row.native_session = "author-" + row.id
        row.base_sha, row.head_sha, row.branch = base, resolve(checkout, "HEAD"), branch
        git(checkout, "push", str(mirror), f"{row.head_sha}:refs/heads/{branch}")
        run = db.get(Run, row.run_id)
        row.checks = [dict(command=c, head_sha=row.head_sha, exit_code=0, output="ok") for c in run.checks]
        verification.publish(worker, db, row, db.get(Project, row.project_id), run)
        db.flush()
        qa = verify(db, worker)
        assert qa.status == "review"
    from agensh_factory import conflict_jobs
    from agensh_factory.models import Conflict

    conflict_jobs.advance(worker.sessions, worker.settings)
    with worker.sessions() as db:
        original, recheck = db.scalars(select(Conflict).order_by(Conflict.created_at))
        assert original.resolution_id == recheck.id
        assert recheck.status == "clean" and recheck.head_sha == qa.head_sha
        assert resolve(mirror, "main") == base


def test_first_ambiguous_merge_asks_and_continue_requires_this_answer(client, project, worker):
    from agensh_factory import parallel as joins
    from agensh_factory.gitops import workspace

    _, url, _, mirror = parallel(client, project, worker)
    key, _ = roots(worker, conflict=True)
    with worker.sessions.begin() as db:
        row = Admission(db, 2).next()
        assert row.id == key
        issues = []
        path, base, branch = workspace(
            worker.settings, db.get(Project, row.project_id), row, conflicts=issues
        )
        row.base_sha, row.branch = base, branch
        [text] = issues
        issue = joins.Clash(text.tree, text.parents, (b"deleted.txt",))
        assert joins.needs_answer(path, issue, [])
        joins.ask(worker, db, row, issue)
        assert row.status == "question" and row.slot is None
    assert client.get(url).json()["items"][-1]["status"] == "question"
    payload = dict(attempt_id=key, answer="Keep both files and merge their contents")
    client.post(url + "/answers", json=payload).raise_for_status()
    client.post(url + "/answers", json=payload).raise_for_status()
    with worker.sessions.begin() as db:
        child = Admission(db, 2).next()
        assert child.flow == row.flow and child.independent_qa
        dialogue = db.get(Task, child.task_id).plan_dialogue
        assert not joins.needs_answer(path, issue, dialogue)
        different = joins.Clash(text.tree, tuple(reversed(text.parents)), issue.paths)
        assert joins.needs_answer(path, different, dialogue)
        assert not Admission(db, 2).next()
        assert resolve(mirror, "main") == base


@pytest.mark.parametrize("drift", ["role", "version", "lost-sibling"])
def test_final_owner_decision_rechecks_parallel_inputs(client, project, worker, drift):
    _, url, _, mirror = parallel(client, project, worker)
    _, parents = roots(worker)
    with worker.sessions.begin() as db:
        dev = implement(db, worker)
        final = verify(db, worker)
        second = db.get(Task, parents[1].task_id)
        if drift == "role":
            second.agent = {"role": "reviewer"}
        elif drift == "version":
            second.version += 1
        else:
            # Even forged, internally consistent final receipts cannot drop a reviewed sibling.
            for row in (dev, final):
                row.head_sha = parents[0].head_sha
                row.checks = [{**check, "head_sha": row.head_sha} for check in row.checks]
                git(mirror, "update-ref", "refs/heads/" + row.branch, row.head_sha)
            final.flow = {**final.flow, "head_sha": dev.head_sha}
    dest = project_path(project) + "/attempts/" + final.id
    decision = dict(head_sha=final.head_sha, reason="Review combined change")
    assert client.post(dest + "/accept", json=decision).status_code == 409
    assert resolve(mirror, "main") == final.base_sha
    assert client.get(url).json()["state"] == "running"


def test_dependency_is_dispatched_without_waiting_for_unrelated_branch(client, project, worker):
    run, url, body = proposed(client, project, workflow="parallel", workers=2)
    with worker.sessions.begin() as db:
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        db.get(Attempt, body["proposal_id"]).base_sha = resolve(mirror, "main")
    body["steps"][2]["depends_on"] = [1]
    plan = client.post(url + "/approve", json={**body, "combine_leaves": True}).raise_for_status().json()
    assert plan["steps"][3]["depends_on"] == [2, 3]
    with worker.sessions.begin() as db:
        devs = [Admission(db, 2).next() for _ in range(2)]
        first, other = sorted(devs, key=lambda r: db.get(Task, r.task_id).plan_step)
        first.native_session = "first"
        candidate(db, worker.settings, first)
        verification.publish(worker, db, first, db.get(Project, first.project_id), db.get(Run, run["id"]))
        db.flush()
        qa = verify(db, worker)
        advance(db, worker.settings)
        db.flush()
        next_task = Admission(db, 2).next()
        assert next_task.task_id == plan["items"][3]["id"]
        assert next_task.flow["source_id"] == qa.id
        assert other.status == "running" and other.slot != next_task.slot
        assert not db.scalar(select(Attempt.id).where(Attempt.task_id == plan["items"][4]["id"]))


def test_scopes_separate_parallel_siblings_from_final_goal(client, project, worker):
    from agensh_factory.assignment import instructions
    from agensh_factory.plans import context

    _, url, body = proposed(client, project, workflow="parallel", workers=2)
    with worker.sessions.begin() as db:
        mirror = mirror_path(worker.settings, db.get(Project, project["id"]))
        db.get(Attempt, body["proposal_id"]).base_sha = resolve(mirror, "main")
    body["steps"] = [
        dict(body["steps"][0], title=name, depends_on=parents, criteria="Check " + name)
        for name, parents in [
            ("Contract", []),
            ("Backend API", [1]),
            ("UI components", [1]),
            ("Keyboard interactions", [3]),
            ("Integrated checkout", [2, 4]),
        ]
    ]
    plan = client.post(url + "/approve", json=body).raise_for_status().json()
    with worker.sessions.begin() as db:
        root = Admission(db, 2).next()
        task = db.get(Task, root.task_id)
        prompt = instructions(worker.settings, root, task, brief=context(db, task))
        assert "parallel step 1 of 5" in prompt and "Backend API" in prompt
        assert "Check Backend API" not in prompt
        fourth = db.get(Task, plan["items"][4]["id"])
        brief = context(db, fourth)
        assert [x["step"] for x in brief["inputs"]] == [3]
        assert [x["step"] for x in brief["outside"]] == [2, 5]
        last = context(db, db.get(Task, plan["items"][5]["id"]))
        assert "outside" not in last
        assert [x["step"] for x in last["inputs"]] == [1, 2, 3, 4]


def test_join_agent_receives_the_scope_of_each_verified_input(client, project, worker):
    from agensh_factory.assignment import instructions
    from agensh_factory.plans import context

    _, _, plan, _ = parallel(client, project, worker, leaves=2)
    join, parents = roots(worker)
    with worker.sessions.begin() as db:
        dev = Admission(db, 2).next()
        assert dev.id == join
        final_task = db.get(Task, dev.task_id)
        prompt = instructions(worker.settings, dev, final_task, brief=context(db, final_task))
        assert all(step["title"] in prompt for step in plan["steps"][:2])
        assert all(parent.head_sha in prompt for parent in parents)
        assert "final combined checkout" in prompt


def test_conflicting_three_input_merge_is_visible_without_a_fake_pair(client, project, worker):
    from agensh_factory import parallel as joins
    from agensh_factory.gitops import workspace

    _, _, _, mirror = parallel(client, project, worker, leaves=3)
    with worker.sessions.begin() as db:
        authors = [implement(db, worker, f"branch {n}\n", "both.txt") for n in range(3)]
        for _ in authors:
            assert verify(db, worker).status == "staged"
        advance(db, worker.settings)
        db.flush()
        row = Admission(db, 2).next()
        issues = []
        checkout, base, branch = workspace(
            worker.settings, db.get(Project, row.project_id), row, conflicts=issues
        )
        [issue] = issues
        assert set(issue.parents) == {a.head_sha for a in authors}
        assert issue.paths == (b"both.txt",)
        joins.record(db, row, issue)
        joins.record(db, row, issue)
        joins.ask(worker, db, row, issue)
        assert resolve(mirror, "main") == base
        assert not git(mirror, "branch", "--list", branch)
        assert resolve(checkout, "HEAD") == issue.parents[0]
    path = project_path(project) + "/conflicts"
    meta = client.get(path + "/summary").raise_for_status().json()
    assert meta["merge_attempts"] == 1 and meta["open"] == 0
    page = client.get(path + "/merges?limit=1").raise_for_status().json()
    assert not page["next_cursor"]
    [entry] = page["items"]
    assert entry["attempt_id"] == row.id and entry["task_id"] == row.task_id
    assert entry["step_status"] == "question"
    assert entry["inputs"] == list(issue.parents)
    assert entry["files"] == ["both.txt"] and entry["path_count"] == 1
    assert not client.get(path).json()
