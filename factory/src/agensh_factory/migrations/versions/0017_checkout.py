"""Last observation of each worker checkout, independent from mirror refs."""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("attempts", sa.Column("checkout", sa.JSON()))


def downgrade():
    op.drop_column("attempts", "checkout")
