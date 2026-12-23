"""Project capacity and soft token allocations pinned on each admitted attempt."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "project_allocations",
        sa.Column("project_id", sa.String(32), sa.ForeignKey("projects.id"), primary_key=True),
        sa.Column("token_limit", sa.BigInteger(), nullable=False),
        sa.Column("reservation_tokens", sa.BigInteger(), nullable=False),
        sa.Column("on_exhaustion", sa.String(10), nullable=False),
        sa.Column("max_workers", sa.Integer(), nullable=False),
        sa.Column("last_dispatch_at", sa.Double()),
        sa.Column("version", sa.Integer(), nullable=False),
    )
    for table in ("runs", "attempts"):
        op.add_column(
            table, sa.Column("reservation_tokens", sa.BigInteger(), server_default="0", nullable=False)
        )
    op.add_column("runs", sa.Column("on_exhaustion", sa.String(10), server_default="pause", nullable=False))


def downgrade():
    op.drop_column("runs", "on_exhaustion")
    for table in ("attempts", "runs"):
        op.drop_column(table, "reservation_tokens")
    op.drop_table("project_allocations")
