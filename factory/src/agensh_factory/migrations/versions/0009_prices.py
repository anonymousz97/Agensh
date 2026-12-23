"""Immutable price versions. Existing usage has no historical price by default."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "prices",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("effective_at", sa.Double(), nullable=False),
        *[
            sa.Column(name + "_micros", sa.BigInteger(), nullable=False)
            for name in ("input", "read", "write", "output")
        ],
        sa.UniqueConstraint("provider", "model", "effective_at", name="uq_price_start"),
        sa.UniqueConstraint("provider", "model", "version", name="uq_price_version"),
    )
    with op.batch_alter_table("usage") as batch:
        batch.add_column(sa.Column("price_id", sa.String(32), nullable=True))
        batch.create_foreign_key("fk_usage_price", "prices", ["price_id"], ["id"])
        batch.create_index("ix_usage_price_id", ["price_id"])


def downgrade():
    with op.batch_alter_table("usage") as batch:
        batch.drop_constraint("fk_usage_price", type_="foreignkey")
        batch.drop_index("ix_usage_price_id")
        batch.drop_column("price_id")
    op.drop_table("prices")
