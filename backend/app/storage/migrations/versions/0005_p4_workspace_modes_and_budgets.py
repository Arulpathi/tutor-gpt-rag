"""Add session mode, persistent AI question count, and global budget windows.

Revision ID: 0005_p4_workspace_modes
Revises: 0004_p3_pgvector_embeddings
Create Date: 2026-12-17 00:15:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_p4_workspace_modes"
down_revision: str | Sequence[str] | None = "0004_p3_pgvector_embeddings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("sessions") as batch_op:
        batch_op.add_column(
            sa.Column("mode", sa.String(length=20), nullable=False, server_default="demo")
        )
        batch_op.add_column(
            sa.Column("ai_questions_used", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.create_check_constraint("ck_sessions_valid_mode", "mode IN ('demo', 'personal')")
        batch_op.create_check_constraint(
            "ck_sessions_ai_questions_non_negative", "ai_questions_used >= 0"
        )

    op.create_table(
        "global_budget_windows",
        sa.Column("budget_key", sa.String(length=64), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("window_seconds > 0", name="ck_global_budget_window_positive"),
        sa.CheckConstraint("used_count >= 0", name="ck_global_budget_used_non_negative"),
        sa.PrimaryKeyConstraint("budget_key"),
    )


def downgrade() -> None:
    op.drop_table("global_budget_windows")
    with op.batch_alter_table("sessions") as batch_op:
        batch_op.drop_constraint("ck_sessions_ai_questions_non_negative", type_="check")
        batch_op.drop_constraint("ck_sessions_valid_mode", type_="check")
        batch_op.drop_column("ai_questions_used")
        batch_op.drop_column("mode")
