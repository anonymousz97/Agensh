"""Track pinned review, verification, plan staging and run preparation."""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("attempts", sa.Column("flow", sa.JSON(none_as_null=True)))
    op.add_column(
        "attempts", sa.Column("independent_qa", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column("tasks", sa.Column("staged_attempt_id", sa.String(32)))
    op.add_column("runs", sa.Column("workflow", sa.String(16), nullable=False, server_default="manual"))
    op.add_column("runs", sa.Column("setup", sa.JSON(none_as_null=True)))
    op.add_column("projects", sa.Column("setup", sa.JSON(none_as_null=True)))


def downgrade():
    for table, condition in [
        ("attempts", "flow IS NOT NULL OR independent_qa = 1"),
        ("tasks", "staged_attempt_id IS NOT NULL"),
        ("runs", "workflow != 'manual' OR setup IS NOT NULL"),
        ("projects", "setup IS NOT NULL"),
    ]:
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {table} WHERE {condition}")):
            raise RuntimeError(f"Cannot discard existing workflow history in {table}")
    op.drop_column("projects", "setup")
    op.drop_column("runs", "setup")
    op.drop_column("runs", "workflow")
    op.drop_column("tasks", "staged_attempt_id")
    op.drop_column("attempts", "independent_qa")
    op.drop_column("attempts", "flow")
