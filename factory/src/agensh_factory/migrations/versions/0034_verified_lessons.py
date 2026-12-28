"""Record approved project lessons and the assignments that received them."""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "lessons",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("project_id", sa.String(32), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("attempt_id", sa.String(32), sa.ForeignKey("attempts.id"), nullable=False),
        sa.Column("head_sha", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("check_index", sa.Integer(), nullable=False),
        sa.Column("observation", sa.String(500), nullable=False),
        sa.Column("suite", sa.String(64), nullable=False),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.Double(), nullable=False),
        sa.Column("verified_by", sa.String(120)),
        sa.Column("verified_at", sa.Double()),
        sa.Column("retired_by", sa.String(120)),
        sa.Column("retired_at", sa.Double()),
        sa.UniqueConstraint("project_id", "revision", name="uq_lessons_project_revision"),
    )
    op.create_index("ix_lessons_scope", "lessons", ["project_id", "status", "kind", "verified_at"])
    op.create_table(
        "lesson_uses",
        sa.Column("attempt_id", sa.String(32), sa.ForeignKey("attempts.id"), primary_key=True),
        sa.Column("lesson_id", sa.String(32), sa.ForeignKey("lessons.id"), primary_key=True),
        sa.Column("generation", sa.String(100), nullable=False),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("created_at", sa.Double(), nullable=False),
    )
    op.create_index("ix_lesson_uses_lesson_id", "lesson_uses", ["lesson_id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM lessons LIMIT 1")):
        raise RuntimeError("Cannot discard project lessons or their assignment history")
    op.drop_table("lesson_uses")
    op.drop_table("lessons")
