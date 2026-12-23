"""Hold restored deployments in read-only mode until explicitly reconciled."""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("control", sa.Column("restore_id", sa.String(32), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM control WHERE restore_id IS NOT NULL")):
        raise RuntimeError("Reconcile the restored deployment before removing its hold")
    op.drop_column("control", "restore_id")
