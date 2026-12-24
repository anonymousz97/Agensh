"""Versioned role policies and immutable model choices for each new assignment."""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "agent_policies",
        sa.Column("scope", sa.String(32), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("created_at", sa.Double(), nullable=False),
        sa.Column("profiles", sa.JSON(), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("disabled_models", sa.JSON(), nullable=False),
    )
    op.add_column("tasks", sa.Column("agent", sa.JSON(), nullable=True))
    op.add_column("runs", sa.Column("effort", sa.String(32), nullable=True))
    op.add_column("attempts", sa.Column("agent_role", sa.String(32), nullable=True))
    op.add_column("attempts", sa.Column("agent_profile", sa.JSON(), nullable=True))


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM attempts WHERE agent_role IS NOT NULL AND status IN ('queued','running','unknown')"
        )
    ):
        raise RuntimeError("Drain and reconcile agent assignments before removing their profiles")
    op.drop_column("attempts", "agent_profile")
    op.drop_column("attempts", "agent_role")
    op.drop_column("runs", "effort")
    op.drop_column("tasks", "agent")
    op.drop_table("agent_policies")
