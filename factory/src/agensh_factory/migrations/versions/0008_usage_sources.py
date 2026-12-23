"""Versioned usage source cursors, normalized counters and window indexes."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

FIELDS = {
    "cache_creation_tokens": sa.Integer(),
    "reasoning_tokens": sa.Integer(),
    "source_id": sa.String(100),
    "source_position": sa.BigInteger(),
    "request_id": sa.String(100),
    "generation": sa.String(100),
    "provider": sa.String(64),
    "raw_usage": sa.JSON(),
}
INDEXES = {
    "ix_usage_project_time": ["project_id", "created_at", "id"],
    "ix_usage_project_run_time": ["project_id", "run_id", "created_at", "id"],
    "ix_usage_feed": ["project_id", "source_id"],
}


def upgrade():
    for name, kind in FIELDS.items():
        op.add_column("usage", sa.Column(name, kind, nullable=True))
    for name, keys in INDEXES.items():
        op.create_index(name, "usage", keys)
    op.create_table(
        "usage_feeds",
        sa.Column("project_id", sa.String(32), sa.ForeignKey("projects.id"), primary_key=True),
        sa.Column("source_id", sa.String(100), primary_key=True),
        sa.Column("identity", sa.String(100)),
        sa.Column("offset", sa.BigInteger(), nullable=False),
        sa.Column("line", sa.BigInteger(), nullable=False),
        sa.Column("guard", sa.String(64)),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("observed_at", sa.Double(), nullable=False),
        sa.Column("snapshot", sa.JSON()),
        sa.Column("attempt_id", sa.String(32)),
        sa.Column("generation", sa.String(100)),
        sa.Column("run_id", sa.String(32)),
    )


def downgrade():
    op.drop_table("usage_feeds")
    for name in INDEXES:
        op.drop_index(name, table_name="usage")
    with op.batch_alter_table("usage") as batch:
        for name in FIELDS:
            batch.drop_column(name)
