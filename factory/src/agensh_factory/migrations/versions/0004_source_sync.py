"""Pin a source commit and scope sync idempotency to its project."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("attempts") as batch:
        batch.add_column(sa.Column("source_sha", sa.String(64), nullable=True))
        batch.add_column(sa.Column("sync_key", sa.String(100), nullable=True))
        batch.create_unique_constraint("uq_attempts_source_sync", ["project_id", "sync_key"])


def downgrade():
    with op.batch_alter_table("attempts") as batch:
        batch.drop_constraint("uq_attempts_source_sync", type_="unique")
        batch.drop_column("sync_key")
        batch.drop_column("source_sha")
