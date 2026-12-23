"""Pin the one accepted attempt with the existing terminal task transition."""

import json

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def _verified(row):
    head = row.head_sha
    review = json.loads(row.review or "null") or {}
    checks = json.loads(row.checks or "null") or []
    if not head or not isinstance(review, dict) or not review.get("actor") or review.get("head_sha") != head:
        return False
    if not checks or not all(
        isinstance(c, dict)
        and c.get("head_sha") == head
        and type(c.get("exit_code")) is int
        and c["exit_code"] == 0
        for c in checks
    ):
        return False
    if row.require_pr or row.delivery == "gitea" or row.state:
        receipt = json.loads(row.receipt or "null") or {}
        return (
            row.delivery == "gitea"
            and row.state == "merged"
            and row.merged_head == head
            and isinstance(receipt, dict)
            and receipt.get("phase") == "merged"
            and receipt.get("merge_sha") == head
        )
    return row.run_id is None or row.delivery == "local"


def upgrade():
    conn = op.get_bind()
    # MySQL can commit the DDL independently of the data backfill.
    if "accepted_attempt_id" not in {column["name"] for column in sa.inspect(conn).get_columns("tasks")}:
        op.add_column("tasks", sa.Column("accepted_attempt_id", sa.String(32)))
    cursor = ""
    while True:
        rows = conn.execute(
            sa.text("""
          SELECT t.id, a.id AS attempt_id, a.head_sha, a.review, a.checks, a.run_id, p.require_pr,
                 r.delivery, d.head_sha AS merged_head, d.state, d.receipt
          FROM tasks t JOIN projects p ON p.id=t.project_id
          JOIN attempts a ON a.id=(SELECT b.id FROM attempts b WHERE b.task_id=t.id
              AND b.project_id=t.project_id ORDER BY b.created_at DESC,b.id DESC LIMIT 1)
          LEFT JOIN runs r ON r.id=a.run_id AND r.project_id=t.project_id
          LEFT JOIN deliveries d ON d.attempt_id=a.id AND d.project_id=t.project_id AND d.run_id=r.id
          WHERE t.status='done' AND a.status='accepted' AND t.id>:cursor
          ORDER BY t.id LIMIT 100"""),
            {"cursor": cursor},
        ).all()
        if not rows:
            break
        updates = [{"attempt": r.attempt_id, "id": r.id} for r in rows if _verified(r)]
        if updates:
            conn.execute(sa.text("UPDATE tasks SET accepted_attempt_id=:attempt WHERE id=:id"), updates)
        cursor = rows[-1].id


def downgrade():
    op.drop_column("tasks", "accepted_attempt_id")
