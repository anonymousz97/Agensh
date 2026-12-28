"""Require independently recorded observations for each product criterion when enabled."""

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("projects", "runs"):
        op.add_column(
            table,
            sa.Column("require_product_acceptance", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    op.create_table(
        "product_reviews",
        sa.Column("attempt_id", sa.String(32), sa.ForeignKey("attempts.id"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("entries", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Double(), nullable=False),
    )


def downgrade():
    for query in (
        "SELECT 1 FROM product_reviews LIMIT 1",
        "SELECT 1 FROM runs WHERE require_product_acceptance LIMIT 1",
        "SELECT 1 FROM projects WHERE require_product_acceptance LIMIT 1",
    ):
        if op.get_bind().scalar(sa.text(query)):
            raise RuntimeError("Cannot discard product acceptance policy or evidence")
    op.drop_table("product_reviews")
    for table in ("runs", "projects"):
        op.drop_column(table, "require_product_acceptance")
