"""Project runs and ACP telemetry cursor"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "runs",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("project_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("runtime", sa.String(length=16), nullable=False),
        sa.Column("harness", sa.String(length=16), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("workers", sa.Integer(), nullable=False),
        sa.Column("timeout", sa.Integer(), nullable=False),
        sa.Column("duration", sa.Integer(), nullable=False),
        sa.Column("token_limit", sa.BigInteger(), nullable=False),
        sa.Column("checks", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("desired_state", sa.String(length=20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.Double(), nullable=True),
        sa.Column("ended_at", sa.Double(), nullable=True),
        sa.Column("heartbeat_at", sa.Double(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("preflight", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.Double(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_runs_project_id"), "runs", ["project_id"], unique=False)
    op.create_table(
        "run_commands",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(length=120), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Double(), nullable=False),
        sa.Column("finished_at", sa.Double(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "idempotency_key"),
    )
    op.create_index(op.f("ix_run_commands_run_id"), "run_commands", ["run_id"], unique=False)

    with op.batch_alter_table("attempts") as batch:
        batch.add_column(sa.Column("run_id", sa.String(32), nullable=True))
        batch.add_column(sa.Column("native_session", sa.String(120), nullable=True))
        batch.add_column(sa.Column("telemetry_offset", sa.BigInteger(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("telemetry_identity", sa.String(100), nullable=True))
        batch.add_column(sa.Column("telemetry_error", sa.Text(), nullable=True))
        batch.create_index("ix_attempts_run_id", ["run_id"])
        batch.create_foreign_key("fk_attempts_run", "runs", ["run_id"], ["id"])
    with op.batch_alter_table("events") as batch:
        batch.add_column(sa.Column("source_key", sa.String(200), nullable=True))
        batch.create_unique_constraint("uq_events_source", ["project_id", "source_key"])
    with op.batch_alter_table("usage") as batch:
        batch.add_column(sa.Column("run_id", sa.String(32), nullable=True))
        batch.create_index("ix_usage_run_id", ["run_id"])
        batch.create_foreign_key("fk_usage_run", "runs", ["run_id"], ["id"])


def downgrade():
    with op.batch_alter_table("usage") as batch:
        batch.drop_constraint("fk_usage_run", type_="foreignkey")
        batch.drop_index("ix_usage_run_id")
        batch.drop_column("run_id")
    with op.batch_alter_table("events") as batch:
        batch.drop_constraint("uq_events_source", type_="unique")
        batch.drop_column("source_key")
    with op.batch_alter_table("attempts") as batch:
        batch.drop_constraint("fk_attempts_run", type_="foreignkey")
        batch.drop_index("ix_attempts_run_id")
        for column in (
            "telemetry_error",
            "telemetry_identity",
            "telemetry_offset",
            "native_session",
            "run_id",
        ):
            batch.drop_column(column)
    # MySQL may use these indexes for foreign keys; DROP TABLE removes them safely.
    op.drop_table("run_commands")
    op.drop_table("runs")
