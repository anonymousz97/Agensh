"""Keep the committed handoff and partial check progress with the leased attempt."""

import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("attempts", sa.Column("worker_checkpoint", sa.JSON(none_as_null=True)))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM attempts WHERE worker_checkpoint IS NOT NULL")):
        raise RuntimeError("Cannot discard worker checkpoint evidence")
    op.drop_column("attempts", "worker_checkpoint")
