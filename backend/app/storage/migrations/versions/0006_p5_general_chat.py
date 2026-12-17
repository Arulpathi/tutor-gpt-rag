"""Add independent general chat quota and immutable conversation mode.

Revision ID: 0006_p5_general_chat
Revises: 0005_p4_workspace_modes
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_p5_general_chat"
down_revision: str | Sequence[str] | None = "0005_p4_workspace_modes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("sessions") as batch_op:
        batch_op.add_column(
            sa.Column(
                "general_ai_questions_used",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch_op.create_check_constraint(
            "ck_sessions_general_ai_non_negative", "general_ai_questions_used >= 0"
        )
    with op.batch_alter_table("conversations") as batch_op:
        batch_op.add_column(
            sa.Column("chat_mode", sa.String(16), nullable=False, server_default="documents")
        )
        batch_op.create_check_constraint(
            "ck_conversations_chat_mode", "chat_mode IN ('documents', 'general')"
        )


def downgrade() -> None:
    # Never relabel stored general content as document-grounded during a rollback.
    if (
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM conversations WHERE chat_mode = 'general'"))
        .scalar_one()
    ):
        raise RuntimeError("Cannot downgrade while general conversations still exist.")
    with op.batch_alter_table("conversations") as batch_op:
        batch_op.drop_constraint("ck_conversations_chat_mode", type_="check")
        batch_op.drop_column("chat_mode")
    with op.batch_alter_table("sessions") as batch_op:
        batch_op.drop_constraint("ck_sessions_general_ai_non_negative", type_="check")
        batch_op.drop_column("general_ai_questions_used")
