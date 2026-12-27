"""Keep a separate time window for an owner-renewed local run."""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("runs", sa.Column("renewed_at", sa.Double()))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM runs WHERE renewed_at IS NOT NULL")):
        raise RuntimeError("Cannot discard the renewal history of a Project Run")
    op.drop_column("runs", "renewed_at")
