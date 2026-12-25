"""Check measured denominators, retry scope, credit attribution, visibility and coverage."""

import time

from conftest import task
from test_auth import member

from agensh_factory.models import Attempt, Event, Run, Task
from agensh_factory.telemetry import record


def get(client, p, **filters):
    res = client.get(f"/api/projects/{p['id']}/usage", params={"include_efficiency": "true", **filters})
    assert res.status_code == 200, res.text
    return res.json()["efficiency"]


def insert(db, p, t, stamp, status, role="main", run=None):
    a = Attempt(
        project_id=p["id"],
        task_id=t["id"],
        idempotency_key=f"key-{stamp}",
        runtime="agensh",
        status=status,
        agent_role=role,
        created_at=stamp,
        started_at=stamp,
        ended_at=stamp + 5,
        run_id=run,
    )
    db.add(a)
    db.flush()
    if status == "accepted":
        item = db.get(Task, t["id"])
        item.status = "done"
        item.accepted_attempt_id = a.id
    return a.id


def log(db, p, a, key, inputs, outputs, cache, model="gpt-6.3-astra", ts=None):
    counters = {"input_tokens": inputs, "output_tokens": outputs}
    if cache is not None:
        counters["cached_input_tokens"] = cache
    record(db, p["id"], key, {"agent": "test", "model": model, "usage": counters, "ts": ts}, a)


def test_credits_ratio_retry_and_rankings_count_only_measured_team_work(client, project):
    t = task(client, project)
    other = task(client, project, title="Another task")
    now = time.time()
    with client.app.state.sessions.begin() as db:
        run = Run(project_id=project["id"], name="run", runtime="agensh", checks=[])
        db.add(run)
        db.flush()
        failed = insert(db, project, t, now - 400, "failed")
        accepted = insert(db, project, t, now - 20, "accepted", "helper", run.id)
        cancelled = insert(db, project, other, now - 10, "cancelled")
        log(db, project, failed, "x", 100, 10, 90, ts=now - 400)
        log(db, project, accepted, "y", 200, 20, 80, "gpt-6.2-sol")
        log(db, project, accepted, "z", 100, 10, 0, "gpt-6.2-sol")
        log(db, project, cancelled, "stop", 100, 10, 90)
        record(
            db,
            project["id"],
            "final",
            {"agent": "final-evaluation", "usage": {"input_tokens": 50000, "output_tokens": 25000}},
        )
        db.add(
            Event(
                project_id=project["id"],
                attempt_id=failed,
                kind="acp.optimization.warning",
                detail={"status": "repeated_action", "private": "Never expose"},
                actor="agensh",
                created_at=now - 400,
            )
        )
    r = get(client, project)
    assert r["tokens"] == 550 and r["accepted_tasks"] == 1 and r["tokens_per_accepted"] == 550
    assert r["attempts_with_time"] == 3 and r["mean_seconds"] == 5
    assert r["failed_tokens"] == 110 and r["cancelled_tokens"] == 110 and r["retry_tokens"] == 330
    assert r["cached_tokens"] == 260 and r["uncached_tokens"] == 240 and r["cache_hit_rate"] == 0.52
    assert r["credits"] == 0.0445 and r["credits_per_accepted"] == 0.0445 and r["priced_records"] == 4
    assert [(r["model"], r["credits"]) for r in r["credit_models"]] == [
        ("gpt-6.3-astra", 0.0258),
        ("gpt-6.2-sol", 0.0187),
    ]
    assert [(r["name"], r["tokens"]) for r in r["top_agents"]] == [("helper", 330), ("main", 220)]
    assert [(r["id"], r["tokens"]) for r in r["top_tasks"]] == [(t["id"], 440), (other["id"], 110)]
    assert len(r["signals"]) == 1 and r["signals"][0]["status"] == "repeated_action"
    assert "Never expose" not in str(r)
    assert get(client, project, window_minutes=1)["tokens"] == 440
    scoped = get(client, project, run_id=run.id)
    assert scoped["tokens"] == 330 and scoped["retry_tokens"] == 330
    assert scoped["signals"] == [] and scoped["top_projects"] == []
    assert get(client, project, attempt_id=failed)["credits_per_accepted"] is None
    assert get(client, project, attempt_id=accepted)["credits"] == 0.0187


def test_unknown_model_and_incomplete_cache_never_infer_rates_or_false_zero(client, project):
    t = task(client, project)
    none = get(client, project)
    assert none["tokens"] is None and none["credits"] is None and none["cache_hit_rate"] is None
    with client.app.state.sessions.begin() as db:
        a = insert(db, project, t, time.time() - 10, "accepted")
        log(db, project, a, "unknown", 20, 5, 0, "unknown")
        log(db, project, a, "incomplete", 40, 10, None)
        record(db, project["id"], "absent", {}, a)
    r = get(client, project)
    assert r["tokens"] == 75 and r["measured"] == 2 and r["records"] == 3
    assert r["cached_tokens"] == 0 and r["uncached_tokens"] == 20 and r["cached_records"] == 1
    assert r["cache_hit_rate"] == 0 and r["priced_records"] == 0 and r["credits"] is None
    assert r["credits_per_accepted"] is None and r["tokens_per_accepted"] is None
    with client.app.state.sessions.begin() as db:
        log(db, project, a, "known", 10, 3, 0)
    partial = get(client, project)
    assert partial["credits"] == 0.005 and partial["priced_records"] == 1
    assert partial["credits_per_accepted"] is None


def test_top_projects_filter_before_ranking_and_after_revocation(client, project, repository):
    peer = member(client)
    hidden = client.post("/api/projects", json={"name": "Restricted", "repository": str(repository)}).json()
    grant = f"/api/projects/{project['id']}/members/alice"
    assert client.put(grant, json={"role": "viewer"}).is_success
    with client.app.state.sessions.begin() as db:
        log(db, project, None, "one", 8, 2, None)
        log(db, hidden, None, "two", 8000, 0, 0)
    assert get(client, project)["top_projects"][0]["id"] == hidden["id"]
    assert get(peer, project)["top_projects"] == [
        {"id": project["id"], "name": project["name"], "tokens": 10}
    ]
    assert client.delete(grant).is_success
    assert peer.get(f"/api/projects/{project['id']}/usage?include_efficiency=true").status_code == 403


def test_per_accepted_uses_assigned_tariff_skips_final_and_mixed_currency(client, project):
    from agensh_factory.pricing import publish

    t = task(client, project)
    with client.app.state.sessions.begin() as db:
        for model, currency in (("alpha", "USD"), ("beta", "EUR")):
            publish(
                db,
                provider="codex",
                model=model,
                version="v1",
                effective_at=0,
                currency=currency,
                input_rate="2",
                read_rate="1",
                write_rate="2",
                output_rate="10",
            )
        a = insert(db, project, t, time.time() - 30, "accepted")
        log(db, project, a, "usd", 1000000, 100000, 500000, "alpha")
        record(
            db,
            project["id"],
            "final",
            {"agent": "final-evaluation", "usage": {"input_tokens": 700, "output_tokens": 99}},
        )
    assert get(client, project)["cost_per_accepted"] == {"currency": "USD", "amount": "2.5"}
    with client.app.state.sessions.begin() as db:
        log(db, project, a, "eur", 100, 10, 40, "beta")
    assert get(client, project)["cost_per_accepted"] is None


def test_proxy_only_does_not_imply_zero_failed_or_retry_tokens(client, project):
    with client.app.state.sessions.begin() as db:
        log(db, project, None, "proxy", 50, 5, 0)
    r = get(client, project)
    assert r["tokens"] == 55 and r["attributed_records"] == 0
    assert r["failed_tokens"] is r["cancelled_tokens"] is r["retry_tokens"] is None
    assert r["mean_seconds"] is None and r["tokens_per_accepted"] is None
    assert r["top_tasks"] == [] and r["top_agents"][0]["tokens"] == 55


def test_multi_agent_attempt_is_timed_once_and_top_five_are_stable(client, project):
    t = task(client, project)
    other = task(client, project, title="Second")
    with client.app.state.sessions.begin() as db:
        first = insert(db, project, t, time.time() - 300, "accepted", role=None)
        second = insert(db, project, other, time.time() - 70, "accepted", role="developer")
        db.get(Attempt, second).ended_at -= 4
        for i in range(6):
            record(
                db,
                project["id"],
                f"r{i}",
                {
                    "agent": f"tool{i}",
                    "usage": {"input_tokens": 10 + i, "output_tokens": 0, "cached_input_tokens": 0},
                },
                first,
            )
        log(db, project, second, "last", 10, 5, 0)
    r = get(client, project)
    assert r["attempts_with_time"] == 2 and r["mean_seconds"] == 3
    assert r["tokens"] == 90 and r["accepted_tasks"] == 2 and r["tokens_per_accepted"] == 45
    assert r["attributed_records"] == 7
    assert [e["name"] for e in r["top_agents"]] == ["developer", "tool5", "tool4", "tool3", "tool2"]
    assert [(e["id"], e["tokens"]) for e in r["top_tasks"]] == [(t["id"], 75), (other["id"], 15)]
    assert r["priced_records"] == 1 and r["credits_per_accepted"] is None


def test_efficiency_reuses_the_versioned_tariff_lookup_when_all_records_belong_to_team(client, project):
    from sqlalchemy import event

    t = task(client, project)
    with client.app.state.sessions.begin() as db:
        a = insert(db, project, t, time.time() - 100, "accepted")
        log(db, project, a, "all", 10, 5, 0)
        engine = db.get_bind()
    sql = []

    def count(conn, cursor, statement, parameters, ctx, many):
        sql.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        assert get(client, project)["tokens_per_accepted"] == 15
    finally:
        event.remove(engine, "before_cursor_execute", count)
    # Keep the expensive per-price aggregation at one scan.
    assert len([s for s in sql if "JOIN prices" in s]) == 1
    assert len([s for s in sql if "JOIN attempts ON" in s]) <= 2


def test_standard_rates_only_match_exact_observed_codex_identifiers(client, project):
    t = task(client, project)
    with client.app.state.sessions.begin() as db:
        a = insert(db, project, t, time.time() - 30, "accepted")
        log(db, project, a, "accent", 1000, 500, 0, "gpt-6.3-astrá")
        log(db, project, a, "case", 1000, 500, 0, "GPT-6.2-SOL")
        record(
            db,
            project["id"],
            "other",
            {
                "model": "gpt-6.2-sol",
                "usage": {"input_tokens": 1, "output_tokens": 1, "cached_input_tokens": 0},
            },
            a,
            provider="codeX",
        )
    r = get(client, project)
    assert r["priced_records"] == 0 and r["credits"] is None and r["credit_models"] == []
    assert r["measured"] == 3 and r["tokens"] == 3002


def test_top_projects_reuses_current_total_including_measured_zero_and_stays_bounded(
    client, project, repository
):
    from agensh_factory.efficiency import top_projects
    from agensh_factory.models import Project

    with client.app.state.sessions.begin() as db:
        p = db.get(Project, project["id"])
        instant = time.time()
        assert top_projects(db, None, None, instant, p, None) == []
        assert top_projects(db, None, None, instant, p, 0) == [dict(id=p.id, name=p.name, tokens=0)]
        # A later write must not alter the project's previously measured snapshot.
        log(db, project, None, "after", 444, 0, 0, ts=instant - 1)
        for n in range(7):
            q = Project(name=f"Other {n}", repository=str(repository))
            db.add(q)
            db.flush()
            log(db, {"id": q.id}, None, "entry", 60 + n, 0, 0, ts=instant - 1)
        assert [x["tokens"] for x in top_projects(db, None, None, instant, p, 0)] == [66, 65, 64, 63, 62]
    ranking = get(client, project)["top_projects"]
    assert [x["tokens"] for x in ranking] == [444, 66, 65, 64, 63]
    assert [x["id"] for x in ranking].count(project["id"]) == 1
