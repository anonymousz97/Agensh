"""Private Gitea delivery, revision decision and one active integration per project."""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "projects", sa.Column("require_pr", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_table(
        "deliveries",
        sa.Column("attempt_id", sa.String(32), sa.ForeignKey("attempts.id"), primary_key=True),
        sa.Column("project_id", sa.String(32), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("run_id", sa.String(32), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("generation", sa.String(100), nullable=False),
        sa.Column("base_sha", sa.String(64), nullable=False),
        sa.Column("head_sha", sa.String(64), nullable=False),
        sa.Column("issue", sa.Integer()),
        sa.Column("pull", sa.Integer()),
        sa.Column("protected_paths", sa.JSON(), nullable=False),
        sa.Column("base_checks", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("decision", sa.JSON()),
        sa.Column("receipt", sa.JSON()),
        sa.Column("error", sa.Text()),
        sa.Column("locked_project", sa.String(32)),
        sa.Column("lease_id", sa.String(32)),
        sa.Column("lease_until", sa.Double()),
        sa.Column("created_at", sa.Double(), nullable=False),
        sa.Column("updated_at", sa.Double(), nullable=False),
        sa.UniqueConstraint("locked_project", name="uq_delivery_active_integration"),
        sa.UniqueConstraint("run_id", "pull", name="uq_delivery_pull"),
    )
    op.create_index("ix_delivery_queue", "deliveries", ["state", "updated_at"])
    op.create_index("ix_delivery_project", "deliveries", ["project_id", "updated_at"])


def downgrade():
    op.drop_table("deliveries")
    op.drop_column("projects", "require_pr")
