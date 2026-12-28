"""Explicit GitHub destinations and durable PR observation work."""

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("projects", "runs"):
        op.add_column(table, sa.Column("github_config", sa.JSON(none_as_null=True)))
    op.add_column("deliveries", sa.Column("external", sa.JSON(none_as_null=True)))
    op.add_column("deliveries", sa.Column("next_sync_at", sa.Double()))
    op.create_index("ix_delivery_sync", "deliveries", ["next_sync_at", "attempt_id"])


def downgrade():
    for query in (
        "SELECT count(*) FROM projects WHERE github_config IS NOT NULL",
        "SELECT count(*) FROM runs WHERE github_config IS NOT NULL OR delivery = 'github'",
        "SELECT count(*) FROM deliveries WHERE external IS NOT NULL OR next_sync_at IS NOT NULL",
    ):
        if op.get_bind().scalar(sa.text(query)):
            raise RuntimeError("Cannot discard GitHub configuration or delivery evidence")
    op.drop_index("ix_delivery_sync", table_name="deliveries")
    op.drop_column("deliveries", "next_sync_at")
    op.drop_column("deliveries", "external")
    for table in ("runs", "projects"):
        op.drop_column(table, "github_config")
