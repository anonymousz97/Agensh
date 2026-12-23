"""Durable merge observations and rechecks, preserving completed checks."""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

columns = [
    sa.Column("created_at", sa.Double, nullable=False, server_default="0"),
    sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    sa.Column("requested_by", sa.String(120)),
    sa.Column("request_key", sa.String(100)),
    sa.Column("lease_id", sa.String(32)),
    sa.Column("lease_until", sa.Double),
    sa.Column("tries", sa.Integer, nullable=False, server_default="0"),
    sa.Column("path_count", sa.Integer),
    sa.Column("recheck_of", sa.String(32)),
    sa.Column("resolution_id", sa.String(32)),
]
indexes = {
    "uq_conflict_request": ["project_id", "request_key"],
    "ix_conflict_claim": ["status", "lease_until", "created_at", "id"],
    "ix_conflict_page": ["project_id", "created_at", "id"],
    "ix_conflict_status": ["project_id", "status", "created_at", "id"],
    "ix_conflicts_recheck_of": ["recheck_of"],
}


def upgrade():
    for column in columns:
        op.add_column("conflicts", column)
    op.execute("UPDATE conflicts SET created_at=checked_at, requested_by=owner")
    for name, fields in indexes.items():
        op.create_index(name, "conflicts", fields, unique=name.startswith("uq_"))


def downgrade():
    for name in reversed(indexes):
        op.drop_index(name, table_name="conflicts")
    for column in reversed(columns):
        op.drop_column("conflicts", column.name)
