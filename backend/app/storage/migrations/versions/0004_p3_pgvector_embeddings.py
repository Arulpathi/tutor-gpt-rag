"""Add pgvector extension and generation-fenced chunk_embeddings table.

Revision ID: 0004_p3_pgvector_embeddings
Revises: 0003_p1c_conversations
Create Date: 2026-12-16 07:35:00+00:00

Note: Exact cosine nearest-neighbor search is used initially without HNSW/IVFFlat;
indexes remain purely relational on ownership, model compatibility, and generation.
downgrade() drops chunk_embeddings cleanly and leaves the shared vector extension intact.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0004_p3_pgvector_embeddings"
down_revision: str | Sequence[str] | None = "0003_p1c_conversations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "chunk_embeddings",
        sa.Column("chunk_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("indexing_generation", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("embedding_model", sa.String(length=120), nullable=False),
        sa.Column("embedding_version", sa.String(length=120), nullable=False),
        sa.Column(
            "embedding",
            Vector(384).with_variant(sa.Text(), "sqlite"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("indexing_generation >= 1", name="ck_chunk_embeddings_gen_positive"),
        sa.CheckConstraint("page_number >= 1", name="ck_chunk_embeddings_page_positive"),
        sa.CheckConstraint("chunk_index >= 0", name="ck_chunk_embeddings_index_non_negative"),
        sa.ForeignKeyConstraint(["chunk_id"], ["document_chunks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("chunk_id", "indexing_generation"),
    )
    op.create_index(
        "ix_chunk_embeddings_scope",
        "chunk_embeddings",
        [
            "session_id",
            "document_id",
            "embedding_model",
            "embedding_version",
            "indexing_generation",
        ],
        unique=False,
    )
    op.create_index(
        "ix_chunk_embeddings_document_gen",
        "chunk_embeddings",
        ["document_id", "indexing_generation"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_chunk_embeddings_document_gen", table_name="chunk_embeddings")
    op.drop_index("ix_chunk_embeddings_scope", table_name="chunk_embeddings")
    op.drop_table("chunk_embeddings")
