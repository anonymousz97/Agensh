"""Opt-in project pools, per-attempt route evidence and admission receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "quota_pools",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("project_id", sa.String(32), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("token_limit", sa.BigInteger(), nullable=False),
        sa.Column("reservation_tokens", sa.BigInteger(), nullable=False),
        sa.Column("max_workers", sa.Integer(), nullable=False),
        sa.Column("paused", sa.Boolean(), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.Double(), nullable=False),
        sa.UniqueConstraint("project_id", "name", name="uq_quota_pool_name"),
    )
    if op.get_bind().dialect.name == "sqlite":
        op.execute("ALTER TABLE runs ADD COLUMN quota_pool_id VARCHAR(32) REFERENCES quota_pools(id)")
    else:
        op.add_column(
            "runs",
            sa.Column("quota_pool_id", sa.String(32), sa.ForeignKey("quota_pools.id", name="fk_run_pool")),
        )
    op.add_column("attempts", sa.Column("routing", sa.JSON(none_as_null=True)))
    op.create_table(
        "quota_claims",
        sa.Column("attempt_id", sa.String(32), sa.ForeignKey("attempts.id"), primary_key=True),
        sa.Column("pool_id", sa.String(32), sa.ForeignKey("quota_pools.id"), nullable=False),
        sa.Column("generation", sa.String(100), nullable=False),
        sa.Column("launched_at", sa.Double()),
        sa.Column("acknowledged_at", sa.Double()),
    )
    op.create_index("ix_quota_claims_pool_id", "quota_claims", ["pool_id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM quota_pools")):
        raise RuntimeError("Cannot discard quota policy, reservations or route history")
    op.drop_table("quota_claims")
    op.drop_column("attempts", "routing")
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint("fk_run_pool", "runs", type_="foreignkey")
    op.drop_column("runs", "quota_pool_id")
    op.drop_table("quota_pools")
