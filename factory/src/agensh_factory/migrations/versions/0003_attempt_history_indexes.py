"""Composite indexes for project and run attempt history."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_attempts_project_created_id", "attempts", ["project_id", "created_at", "id"])
    op.create_index(
        "ix_attempts_project_run_created_id", "attempts", ["project_id", "run_id", "created_at", "id"]
    )


def downgrade():
    op.drop_index("ix_attempts_project_run_created_id", table_name="attempts")
    op.drop_index("ix_attempts_project_created_id", table_name="attempts")
