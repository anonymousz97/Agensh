"""Lease and observe runtime preparation independently of work admission."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("runs", sa.Column("delivery", sa.String(16), nullable=False, server_default="local"))
    op.add_column("runs", sa.Column("grace_seconds", sa.Integer(), nullable=False, server_default="60"))
    op.add_column("runs", sa.Column("grace_until", sa.Double()))
    op.add_column("runs", sa.Column("prepare_token", sa.String(32)))
    op.add_column("runs", sa.Column("prepare_until", sa.Double()))
    op.add_column("runs", sa.Column("checkpoint", sa.JSON()))


def downgrade():
    for name in ("checkpoint", "prepare_until", "prepare_token", "grace_until", "grace_seconds", "delivery"):
        op.drop_column("runs", name)
