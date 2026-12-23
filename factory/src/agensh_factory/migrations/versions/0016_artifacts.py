"""Attempt evidence. Only redacted excerpts, separate from operational state."""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "artifacts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("attempt_id", sa.String(32), sa.ForeignKey("attempts.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("head_sha", sa.String(64)),
        sa.Column("text", sa.Text()),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("captured_at", sa.Double(), nullable=False),
        sa.Column("expired_at", sa.Double()),
        sa.UniqueConstraint("attempt_id", "kind", "position", name="uq_attempt_artifact"),
    )


def downgrade():
    op.drop_table("artifacts")
