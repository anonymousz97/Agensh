"""Skip historical local and stopped runs when sampling active delivery containers."""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_runs_delivery_state_project", "runs", ["delivery", "state", "project_id"])


def downgrade():
    op.drop_index("ix_runs_delivery_state_project", table_name="runs")
