"""Extend document lifecycle for indexing and add vector cleanup outbox.

Revision ID: 0002_p1b_indexing_outbox
Revises: 0001_p1a_initial_schema
Create Date: 2026-12-15 06:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_p1b_indexing_outbox"
down_revision: str | Sequence[str] | None = "0001_p1a_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_constraint("ck_documents_valid_status", type_="check")
        batch_op.add_column(
            sa.Column("indexed_chunk_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("indexing_generation", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(sa.Column("embedding_model", sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column("embedding_version", sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("failure_stage", sa.String(length=20), nullable=True))
        batch_op.create_check_constraint(
            "ck_documents_indexed_chunk_count_non_negative",
            "indexed_chunk_count >= 0",
        )
        batch_op.create_check_constraint(
            "ck_documents_indexing_generation_non_negative",
            "indexing_generation >= 0",
        )
        batch_op.create_check_constraint(
            "ck_documents_valid_status",
            "status IN ('uploaded', 'parsing', 'parsed', 'indexing', 'ready', 'failed')",
        )
        batch_op.create_check_constraint(
            "ck_documents_valid_failure_stage",
            "failure_stage IS NULL OR failure_stage IN ('parsing', 'indexing')",
        )

    op.create_table(
        "vector_cleanup_outbox",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("document_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("indexing_generation", sa.Integer(), nullable=True),
        sa.Column("collection_name", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("attempts >= 0", name="ck_outbox_attempts_non_negative"),
        sa.CheckConstraint(
            "indexing_generation IS NULL OR indexing_generation >= 0",
            name="ck_outbox_indexing_generation_non_negative",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_vector_cleanup_outbox_session_id",
        "vector_cleanup_outbox",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        "ix_vector_cleanup_outbox_document_id",
        "vector_cleanup_outbox",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        "ix_vector_cleanup_outbox_next_retry_at",
        "vector_cleanup_outbox",
        ["next_retry_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_vector_cleanup_outbox_next_retry_at", table_name="vector_cleanup_outbox")
    op.drop_index("ix_vector_cleanup_outbox_document_id", table_name="vector_cleanup_outbox")
    op.drop_index("ix_vector_cleanup_outbox_session_id", table_name="vector_cleanup_outbox")
    op.drop_table("vector_cleanup_outbox")

    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_constraint("ck_documents_valid_failure_stage", type_="check")
        batch_op.drop_constraint("ck_documents_valid_status", type_="check")
        batch_op.drop_constraint("ck_documents_indexing_generation_non_negative", type_="check")
        batch_op.drop_constraint("ck_documents_indexed_chunk_count_non_negative", type_="check")
        batch_op.drop_column("failure_stage")
        batch_op.drop_column("indexed_at")
        batch_op.drop_column("embedding_version")
        batch_op.drop_column("embedding_model")
        batch_op.drop_column("indexing_generation")
        batch_op.drop_column("indexed_chunk_count")
        batch_op.create_check_constraint(
            "ck_documents_valid_status",
            "status IN ('uploaded', 'parsing', 'parsed', 'failed')",
        )
