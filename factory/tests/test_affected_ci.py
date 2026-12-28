"""Affected CI is advisory. Only configured commands can produce acceptance receipts."""

import pytest
from alembic import command
from alembic.config import Config
from test_auth import member
from test_runs import create_run, latest

from agensh_factory.models import Event


def test_affected_ci_is_explicit_owner_only_and_pinned_per_run(client, project, settings):
    path = "/api/projects/" + project["id"]
    assert project["affected_ci"] is False
    original = create_run(client, project)
    peer = member(client)
    client.put(path + "/members/alice", json={"role": "operator"}).raise_for_status()
    policy = dict(checks=project["checks"], affected_ci=True)
    assert peer.put(path + "/checks", json=policy).status_code == 403
    assert client.put(path + "/checks", json={**policy, "affected_ci": "yes"}).status_code == 422
    assert client.put(path + "/checks", json=policy).json()["affected_ci"] is True
    assert latest(client, project, original)["affected_ci"] is False
    current = create_run(peer, project)
    assert current["affected_ci"] is True
    assert client.post(path + "/runs", json={"name": "override", "affected_ci": False}).status_code == 422
    # Legacy clients may still update checks without setting this flag.
    assert client.put(path + "/checks", json={"checks": project["checks"]}).json()["affected_ci"] is True
    client.put(path + "/checks", json={**policy, "affected_ci": False}).raise_for_status()
    assert latest(client, project, current)["affected_ci"] is True
    with client.app.state.sessions() as db:
        events = db.query(Event).filter_by(project_id=project["id"], kind="project.affected_ci_updated")
        assert {event.detail["enabled"] for event in events} == {True, False}

    config = Config()
    config.set_main_option(
        "script_location", str(settings.agensh_root / "factory/src/agensh_factory/migrations")
    )
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    with pytest.raises(RuntimeError, match="Affected CI"):
        command.downgrade(config, "0029")
