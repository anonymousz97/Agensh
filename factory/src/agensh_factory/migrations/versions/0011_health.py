"""Ephemeral observations are separate from public global control data."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "worker_snapshot",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("observed_at", sa.Double(), nullable=False),
        sa.Column("samples", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("worker_snapshot")
