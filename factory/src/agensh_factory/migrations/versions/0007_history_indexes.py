"""Index the pages and the latest attempt of each task."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None
indexes = [
    ("tasks", "ix_tasks_project_created_id", ["project_id", "created_at", "id"]),
    ("tasks", "ix_tasks_project_status_created_id", ["project_id", "status", "created_at", "id"]),
    ("runs", "ix_runs_project_created_id", ["project_id", "created_at", "id"]),
    ("events", "ix_events_project_created_id", ["project_id", "created_at", "id"]),
    ("attempts", "ix_attempts_task_created_id", ["task_id", "created_at", "id"]),
]


def upgrade():
    for table, name, columns in indexes:
        op.create_index(name, table, columns)


def downgrade():
    for table, name, _ in reversed(indexes):
        op.drop_index(name, table_name=table)
