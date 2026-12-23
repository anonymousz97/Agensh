"""Serve collision evidence in project order without reading unrelated telemetry."""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_events_project_kind_created", "events", ["project_id", "kind", "created_at", "id"])


def downgrade():
    op.drop_index("ix_events_project_kind_created", table_name="events")
