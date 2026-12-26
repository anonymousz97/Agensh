"""Bind Antigravity runs to a single worker profile without storing credentials."""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("runs", sa.Column("mgy_profile", sa.String(64), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM runs WHERE runtime = 'antigravity'")):
        raise RuntimeError("Cannot drop the profile binding of an existing Antigravity run")
    op.drop_column("runs", "mgy_profile")
