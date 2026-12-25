from pathlib import Path

import pytest
from alembic import command as migration
from alembic.config import Config
from itsdangerous import URLSafeSerializer
from sqlalchemy import MetaData, Table, event, inspect, select

from agensh_factory.attempt_pages import CURSOR_SALT
from agensh_factory.auth import COOKIE
from agensh_factory.models import Attempt, Run, Task, serialize


@pytest.fixture
def history(client, project):
    """Seed tied timestamps across multiple pages, two runs and legacy attempts."""
    with client.app.state.sessions.begin() as db:
        item = Task(project_id=project["id"], title="History", criteria="Fixture")
        runs = [Run(project_id=project["id"], name=name, runtime="checks", checks=[]) for name in ("A", "B")]
        db.add_all([item, *runs])
        db.flush()
        rows = [
            Attempt(
                id=f"{index:032x}",
                project_id=project["id"],
                task_id=item.id,
                run_id=runs[0].id if index < 233 else runs[1].id if index < 240 else None,
                idempotency_key=f"history-{index}",
                runtime="checks",
                created_at=1700000000.125 + (index // 70) * 0.25,
            )
            for index in range(245)
        ]
        db.add_all(rows)
        db.flush()
        return [serialize(row) for row in rows], [run.id for run in runs], item.id


def page(client, project, **params):
    response = client.get(f"/api/projects/{project['id']}/attempts/page", params=params)
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"items", "next_cursor"}
    return response.json()


@pytest.mark.parametrize("scoped", [False, True])
def test_keyset_history_ties_inserts_and_legacy_compatibility(client, project, history, scoped):
    rows, runs, task_id = history
    scope = {"run_id": runs[0]} if scoped else {}
    expected = sorted(
        [row for row in rows if not scoped or row["run_id"] == runs[0]],
        key=lambda row: (row["created_at"], row["id"]),
        reverse=True,
    )
    legacy_path = f"/api/projects/{project['id']}/attempts"
    legacy = client.get(legacy_path, params=scope).json()
    assert isinstance(legacy, list) and len(legacy) == 100
    assert [row["created_at"] for row in legacy] == sorted(
        [row["created_at"] for row in expected], reverse=True
    )[:100]
    assert all(row in expected for row in legacy)

    first = page(client, project, **scope)
    assert first["items"] == expected[:50]
    assert isinstance(first["next_cursor"], str)
    # Insert above the boundary, including at the exact boundary timestamp.
    with client.app.state.sessions.begin() as db:
        for index, timestamp in enumerate((1800000000.5, first["items"][-1]["created_at"])):
            db.add(
                Attempt(
                    id=f"f{index:031x}",
                    project_id=project["id"],
                    task_id=task_id,
                    run_id=runs[0],
                    idempotency_key=f"insert-{index}",
                    runtime="checks",
                    created_at=timestamp,
                )
            )

    collected = list(first["items"])
    cursor = first["next_cursor"]
    while cursor is not None:
        result = page(client, project, **scope, cursor=cursor, limit=100)
        assert result == page(client, project, **scope, cursor=cursor, limit=100)
        collected.extend(result["items"])
        cursor = result["next_cursor"]
    assert collected == expected
    assert len({row["id"] for row in collected}) == len(expected) > 100
    assert page(client, project, **scope)["items"][0]["created_at"] == 1800000000.5
    # New pagination must not change the legacy list's response contract or limit.
    assert len(client.get(legacy_path, params=scope).json()) == 100


def test_history_and_live_can_include_scoped_task_titles(client, project, history, repository):
    _, runs, _ = history
    scope = {"run_id": runs[0], "limit": 100}
    original = page(client, project, **scope)
    titled = page(client, project, with_task_title=True, **scope)
    assert titled["next_cursor"] == original["next_cursor"]
    assert titled["items"] == [{**row, "task_title": "History"} for row in original["items"]]
    assert all("task_title" not in row for row in original["items"])
    more = page(client, project, **scope, with_task_title=True, cursor=titled["next_cursor"])
    assert more["items"] and all(row["task_title"] == "History" for row in more["items"])
    other = page(client, project, run_id=runs[1], limit=1)["items"][0]
    ids = [more["items"][0]["id"], other["id"]]
    url = f"/api/projects/{project['id']}/attempts/live"
    live = client.get(url, params={"run_id": runs[0], "ids": ids, "with_task_title": True})
    assert live.status_code == 200 and live.json() == more["items"][:1]

    # A mismatched historical reference must not pull in another project's title.
    other_project = client.post(
        "/api/projects",
        json={"name": "Other project", "repository": str(repository), "checks": project["checks"]},
    ).json()
    with client.app.state.sessions.begin() as db:
        task = Task(project_id=other_project["id"], title="Other title", criteria="Test")
        db.add(task)
        db.flush()
        db.get(Attempt, ids[0]).task_id = task.id
    fresh = page(client, project, **scope, with_task_title=True, cursor=titled["next_cursor"])
    assert fresh["items"][0]["id"] == ids[0] and fresh["items"][0]["task_title"] is None
    assert client.get(url, params={"ids": ids[0], "with_task_title": True}).json() == fresh["items"][:1]


def test_empty_exact_limit_and_empty_continuation(client, project, history):
    rows, runs, _ = history
    empty_run = client.post(
        f"/api/projects/{project['id']}/runs", json={"name": "Empty", "runtime": "checks"}
    ).json()
    assert page(client, project, run_id=empty_run["id"]) == {"items": [], "next_cursor": None}
    assert page(client, project, run_id=runs[1], limit=7)["next_cursor"] is None
    assert len(page(client, project, limit=1)["items"]) == 1

    first = page(client, project, limit=100)
    assert first["next_cursor"]
    with client.app.state.sessions.begin() as db:
        for row in rows:
            db.delete(db.get(Attempt, row["id"]))
    assert page(client, project, cursor=first["next_cursor"]) == {"items": [], "next_cursor": None}
    assert page(client, project) == {"items": [], "next_cursor": None}


def test_page_parameter_validation(client, project):
    path = f"/api/projects/{project['id']}/attempts/page"
    for limit in ("0", "-1", "101", "1.5", "NaN", "inf", "true", "abc", ""):
        assert client.get(path, params={"limit": limit}).status_code == 422
    for cursor in ("", "x" * 1025, "not-a-cursor", "☃"):
        assert client.get(path, params={"cursor": cursor}).status_code == 422
    for run_id in ("", "x" * 33):
        assert client.get(path, params={"run_id": run_id}).status_code == 422


def test_cursor_payload_validation_and_signature(client, project, history, settings):
    _, runs, _ = history
    path = f"/api/projects/{project['id']}/attempts/page"
    signer = URLSafeSerializer(settings.signing_key, salt=CURSOR_SALT)
    valid = {"project_id": project["id"], "run_id": None, "created_at": 1700000000.125, "id": "0" * 32}
    invalid_payloads = [None, [], "cursor", {}, {**valid, "extra": "ignored?"}]
    invalid_payloads.extend(
        {**valid, "created_at": timestamp}
        for timestamp in (None, True, "1700000000", [], float("nan"), float("inf"), -float("inf"), 10**400)
    )
    invalid_payloads.extend({**valid, "id": value} for value in (None, [], "", "g" * 32, "0" * 33))
    invalid_payloads.extend(
        {key: value for key, value in valid.items() if key != missing} for missing in valid
    )
    for payload in invalid_payloads:
        assert client.get(path, params={"cursor": signer.dumps(payload)}).status_code == 422

    cursor = page(client, project, run_id=runs[0])["next_cursor"]
    # Alter a signature character, and verify the auth token is not an accepted cursor.
    payload, signature = cursor.rsplit(".", 1)
    tampered = payload + "." + ("A" if signature[0] != "A" else "B") + signature[1:]
    for invalid in (tampered, client.cookies.get(COOKIE)):
        assert client.get(path, params={"run_id": runs[0], "cursor": invalid}).status_code == 422


def test_cursor_scope_and_run_validation_before_attempt_query(client, project, repository, history):
    _, runs, _ = history
    response = client.post(
        "/api/projects",
        json={"name": "Other", "repository": str(repository), "checks": project["checks"]},
    )
    assert response.status_code == 201, response.text
    other = response.json()
    response = client.post(
        f"/api/projects/{other['id']}/runs", json={"name": "Other run", "runtime": "checks"}
    )
    assert response.status_code == 201, response.text
    other_run = response.json()
    with client.app.state.sessions.begin() as db:
        item = Task(project_id=other["id"], title="Other task", criteria="Other project")
        db.add(item)
        db.flush()
        foreign = Attempt(
            project_id=other["id"],
            task_id=item.id,
            run_id=other_run["id"],
            idempotency_key="other-project-attempt",
            runtime="checks",
            created_at=1900000000.125,
        )
        db.add(foreign)
        db.flush()
        foreign_id = foreign.id
    assert page(client, other)["items"][0]["id"] == foreign_id
    assert all(row["project_id"] == project["id"] for row in page(client, project)["items"])
    all_cursor = page(client, project)["next_cursor"]
    run_cursor = page(client, project, run_id=runs[0])["next_cursor"]
    queries = []
    with client.app.state.sessions() as db:
        engine = db.get_bind()

    @event.listens_for(engine, "before_cursor_execute")
    def record_query(connection, cursor, statement, parameters, context, executemany):
        queries.append(statement.lower())

    path = f"/api/projects/{project['id']}/attempts/page"
    for params in (
        {"cursor": run_cursor},
        {"run_id": runs[0], "cursor": all_cursor},
        {"run_id": runs[1], "cursor": run_cursor},
    ):
        assert client.get(path, params=params).status_code == 422
    assert (
        client.get(f"/api/projects/{other['id']}/attempts/page", params={"cursor": all_cursor}).status_code
        == 422
    )
    for run_id in (other_run["id"], "0" * 32):
        for extra in ({}, {"cursor": run_cursor}):
            response = client.get(path, params={"run_id": run_id, **extra})
            assert response.status_code == 409
            assert response.json()["detail"] == "Run not found in this project"
    assert not any("from attempts" in statement for statement in queries)
    assert client.get("/api/projects/missing/attempts/page").status_code == 409
    client.cookies.clear()
    for params in ({}, {"run_id": runs[0], "cursor": run_cursor}):
        assert client.get(path, params=params).status_code == 401
    assert not any("from attempts" in statement for statement in queries)


def test_index_migration_roundtrip_preserves_history(client, project, history, settings):
    rows, _, _ = history
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).parents[1] / "src/agensh_factory/migrations")
    )
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    expected_indexes = {
        "ix_attempts_project_created_id": ["project_id", "created_at", "id"],
        "ix_attempts_project_run_created_id": ["project_id", "run_id", "created_at", "id"],
    }
    assert {
        index.name: [column.name for column in index.columns]
        for index in Attempt.__table__.indexes
        if index.name in expected_indexes
    } == expected_indexes
    with client.app.state.sessions() as db:
        engine = db.get_bind()
    for revision in ("0002", "head"):
        if revision == "0002":
            migration.downgrade(config, revision)
        else:
            migration.upgrade(config, revision)
        indexes = {index["name"]: index["column_names"] for index in inspect(engine).get_indexes("attempts")}
        assert {name: columns for name, columns in indexes.items() if name in expected_indexes} == (
            {} if revision == "0002" else expected_indexes
        )
        runs = {index["name"]: index["column_names"] for index in inspect(engine).get_indexes("runs")}
        assert runs.get("ix_runs_delivery_state_project") == (
            None if revision == "0002" else ["delivery", "state", "project_id"]
        )
        assert client.get("/readyz").status_code == (503 if revision == "0002" else 200)
        table = Table("attempts", MetaData(), autoload_with=engine)
        with engine.connect() as connection:
            restored = list(connection.execute(select(table).order_by(table.c.id)).mappings())
        if revision == "0002":
            # Older schemas do not have columns added after the index migration.
            assert restored == [{key: row[key] for key in table.c.keys()} for row in rows]
        else:
            assert restored == rows
    # Downgrading before the account migration drops all revocable sessions.
    assert client.get("/api/me").status_code == 401
    assert client.post(
        "/api/login", json={"username": "operator", "password": "test-password-123"}
    ).is_success
    assert len(page(client, project, limit=100)["items"]) == 100
