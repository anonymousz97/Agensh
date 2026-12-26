"""Keep plans, their conversations and ordered work in the same transactional store."""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "work_plans",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("project_id", sa.String(32), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("run_id", sa.String(32), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("request_key", sa.String(100), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.Double(), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("summary", sa.Text()),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("proposal_id", sa.String(32)),
        sa.Column("approved_by", sa.String(120)),
        sa.Column("dispatch_by", sa.String(120)),
        sa.Column("approved_at", sa.Double()),
        sa.Column("blocked_reason", sa.String(240)),
        sa.UniqueConstraint("project_id", "request_key", name="uq_plan_request"),
    )
    op.create_index("ix_plans_project_run_created", "work_plans", ["project_id", "run_id", "created_at"])
    op.create_index("ix_plans_state", "work_plans", ["state"])
    # Avoid rebuilding tasks while attempts still reference it on SQLite.
    if op.get_bind().dialect.name == "sqlite":
        op.execute("ALTER TABLE tasks ADD COLUMN plan_id VARCHAR(32) REFERENCES work_plans(id)")
    else:
        op.add_column(
            "tasks", sa.Column("plan_id", sa.String(32), sa.ForeignKey("work_plans.id", name="fk_tasks_plan"))
        )
    op.add_column("tasks", sa.Column("plan_step", sa.Integer()))
    op.add_column("tasks", sa.Column("plan_dialogue", sa.JSON()))
    op.create_index("uq_tasks_plan_step", "tasks", ["plan_id", "plan_step"], unique=True)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM work_plans")):
        raise RuntimeError("Cannot remove existing work plans or their approval history")
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint("fk_tasks_plan", "tasks", type_="foreignkey")
    op.drop_index("uq_tasks_plan_step", table_name="tasks")
    for column in ("plan_dialogue", "plan_step", "plan_id"):
        op.drop_column("tasks", column)
    op.drop_table("work_plans")
