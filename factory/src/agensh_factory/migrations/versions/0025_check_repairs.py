"""Record the pinned predecessor of a repair assignment."""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("attempts", sa.Column("repair", sa.JSON(none_as_null=True)))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM attempts WHERE repair IS NOT NULL")):
        raise RuntimeError("Cannot discard existing repair history")
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM events WHERE kind = 'repair.question'")):
        raise RuntimeError("Cannot discard existing repair questions")
    op.drop_column("attempts", "repair")
