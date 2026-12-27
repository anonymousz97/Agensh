"""Explicit per-run recovery and durable provider holds."""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("runs", sa.Column("auto_recover", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("attempts", sa.Column("waiting", sa.JSON(none_as_null=True)))
    op.add_column("attempts", sa.Column("recovery", sa.JSON(none_as_null=True)))


def downgrade():
    for table, condition in [
        ("attempts", "waiting IS NOT NULL OR recovery IS NOT NULL"),
        ("runs", "auto_recover = 1 OR workflow = 'parallel'"),
    ]:
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {table} WHERE {condition}")):
            raise RuntimeError(f"Cannot discard recovery or parallel workflow history in {table}")
    op.drop_column("attempts", "recovery")
    op.drop_column("attempts", "waiting")
    op.drop_column("runs", "auto_recover")
