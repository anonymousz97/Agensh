"""Keep the bootstrap operator outside the database. New accounts start without access."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "accounts",
        sa.Column("username", sa.String(120), primary_key=True),
        sa.Column("password_hash", sa.String(512), nullable=False),
    )
    op.create_table(
        "login_sessions",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("username", sa.String(120), nullable=False, index=True),
        sa.Column("expires_at", sa.Double(), nullable=False, index=True),
    )
    op.create_table(
        "memberships",
        sa.Column("project_id", sa.String(32), sa.ForeignKey("projects.id"), primary_key=True),
        sa.Column("username", sa.String(120), sa.ForeignKey("accounts.username"), primary_key=True),
        sa.Column("role", sa.String(16), nullable=False),
    )


def downgrade():
    op.drop_table("memberships")
    op.drop_table("login_sessions")
    op.drop_table("accounts")
