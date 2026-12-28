"""Opt-in Agensh feedback for projects, run snapshots and attempts."""

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("projects", "runs"):
        op.add_column(
            table, sa.Column("affected_ci", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    op.add_column("attempts", sa.Column("affected_ci", sa.JSON(none_as_null=True)))


def downgrade():
    for query in (
        "SELECT count(*) FROM projects WHERE affected_ci = 1",
        "SELECT count(*) FROM runs WHERE affected_ci = 1",
        "SELECT count(*) FROM attempts WHERE affected_ci IS NOT NULL",
    ):
        if op.get_bind().scalar(sa.text(query)):
            raise RuntimeError("Cannot discard Affected CI configuration or observations")
    for table in ("attempts", "runs", "projects"):
        op.drop_column(table, "affected_ci")
