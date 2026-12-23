"""Bind the outbox to its revision and reserve a unique slot only while in use."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("attempts") as batch:
        batch.add_column(sa.Column("requested_by", sa.String(120)))
        batch.add_column(sa.Column("request_version", sa.Integer()))
        batch.add_column(sa.Column("slot", sa.Integer()))
        batch.add_column(sa.Column("lease_until", sa.Double()))
        batch.add_column(sa.Column("received_at", sa.Double()))
        batch.create_unique_constraint("uq_attempts_active_slot", ["slot"])


def downgrade():
    with op.batch_alter_table("attempts") as batch:
        batch.drop_constraint("uq_attempts_active_slot", type_="unique")
        for column in ("received_at", "lease_until", "slot", "request_version", "requested_by"):
            batch.drop_column(column)
