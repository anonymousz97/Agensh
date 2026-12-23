"""Fence ACP emitters and index turns separately from operator commands."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "session_traces",
        sa.Column("attempt_id", sa.String(32), sa.ForeignKey("attempts.id"), primary_key=True),
        sa.Column("generation", sa.String(100), nullable=False),
        sa.Column("emitter", sa.String(40)),
        sa.Column("last_seq", sa.BigInteger(), nullable=False),
        sa.Column("active_turn", sa.Integer()),
        sa.Column("guard", sa.String(64)),
        sa.Column("last_event_at", sa.Double()),
        sa.Column("activity_at", sa.Double()),
        sa.Column("closed_at", sa.Double()),
        sa.Column("stop_reason", sa.String(120)),
    )
    op.create_table(
        "session_turns",
        sa.Column("attempt_id", sa.String(32), sa.ForeignKey("session_traces.attempt_id"), primary_key=True),
        sa.Column("number", sa.Integer(), primary_key=True),
        sa.Column("started_at", sa.Double(), nullable=False),
        sa.Column("ended_at", sa.Double()),
        sa.Column("stop", sa.String(120)),
        sa.Column("tool_calls", sa.Integer(), nullable=False),
    )
    op.create_index("ix_events_attempt_timeline", "events", ["attempt_id", "created_at", "id"])


def downgrade():
    op.drop_index("ix_events_attempt_timeline", table_name="events")
    op.drop_table("session_turns")
    op.drop_table("session_traces")
