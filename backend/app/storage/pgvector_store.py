"""PostgreSQL + pgvector vector store adapter matching QdrantVectorStore contracts."""

import math
import threading
from collections.abc import Callable, Sequence
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.errors import ConfigurationError, DependencyUnavailableError
from backend.app.storage.database import build_session_factory
from backend.app.storage.models import ChunkEmbeddingRecord, DocumentRecord, utc_now
from backend.app.storage.vector_store import VectorChunkPoint, VectorSearchHit


class PgVectorStore:
    """PostgreSQL pgvector store enforcing exact cosine search and generation fencing."""

    collection_name = "pgvector:chunk_embeddings"

    def __init__(
        self,
        *,
        db_engine: Engine,
        session_factory: sessionmaker[Session] | None = None,
        dimensions: int = 384,
        timeout_seconds: float = 5.0,
        owns_engine: bool = False,
    ) -> None:
        self._engine = db_engine
        self._session_factory = session_factory or build_session_factory(db_engine)
        self.dimensions = dimensions
        self.timeout_seconds = timeout_seconds
        self._owns_engine = owns_engine
        self._lock = threading.RLock()
        self._schema_verified = False

    def _validate_vector(self, vector: Sequence[float]) -> list[float]:
        if len(vector) != self.dimensions:
            raise ConfigurationError(
                f"Expected {self.dimensions}-dimensional vector, got {len(vector)}."
            )
        floats: list[float] = []
        for val in vector:
            fval = float(val)
            if not math.isfinite(fval):
                raise ConfigurationError("Vector contains non-finite numeric values.")
            floats.append(fval)
        return floats

    def ensure_collection_ready(self) -> None:
        """Verify PostgreSQL dialect, pgvector extension, and matching chunk_embeddings schema."""
        if self._schema_verified:
            return
        with self._lock:
            if self._schema_verified:
                return
            if self._engine.dialect.name != "postgresql":
                raise ConfigurationError(
                    "PgVectorStore requires PostgreSQL with pgvector extension enabled."
                )
            try:
                with self._engine.connect() as conn:
                    ext_row = conn.execute(
                        text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                    ).first()
                    if ext_row is None:
                        raise ConfigurationError(
                            "PostgreSQL 'vector' extension is not installed; "
                            "run Alembic migrations (0004_p3_pgvector_embeddings)."
                        )
                    col_type = conn.execute(
                        text(
                            "SELECT format_type(a.atttypid, a.atttypmod) "
                            "FROM pg_attribute a "
                            "JOIN pg_class c ON c.oid = a.attrelid "
                            "JOIN pg_namespace n ON n.oid = c.relnamespace "
                            "WHERE c.relname = 'chunk_embeddings' "
                            "AND n.nspname = current_schema() "
                            "AND a.attname = 'embedding' "
                            "AND NOT a.attisdropped"
                        )
                    ).scalar()
                    if col_type is None:
                        raise ConfigurationError(
                            "Table 'chunk_embeddings' is missing; run Alembic upgrade head."
                        )
                    expected_type = f"vector({self.dimensions})"
                    if str(col_type).lower() != expected_type:
                        raise ConfigurationError(
                            f"Incompatible chunk_embeddings.embedding type '{col_type}' "
                            f"(expected '{expected_type}')."
                        )
                self._schema_verified = True
            except ConfigurationError:
                raise
            except Exception as exc:
                raise DependencyUnavailableError(
                    "pgvector schema compatibility verification failed."
                ) from exc

    def upsert_document_chunks(
        self,
        chunks: Sequence[VectorChunkPoint],
        *,
        embedding_model: str,
        embedding_version: str,
        batch_size: int = 16,
        cancel_check: Callable[[], bool] | None = None,
    ) -> int:
        """Idempotently upsert generation-scoped chunk vectors into PostgreSQL."""
        if not chunks:
            return 0
        if cancel_check is not None and cancel_check():
            return 0
        self.ensure_collection_ready()

        upserted = 0
        now = utc_now()
        try:
            for start in range(0, len(chunks), batch_size):
                if cancel_check is not None and cancel_check():
                    break
                batch = chunks[start : start + batch_size]
                rows = [
                    {
                        "chunk_id": item.chunk_id,
                        "indexing_generation": item.indexing_generation,
                        "document_id": item.document_id,
                        "session_id": item.session_id,
                        "page_number": item.page_number,
                        "chunk_index": item.chunk_index,
                        "embedding_model": embedding_model,
                        "embedding_version": embedding_version,
                        "embedding": self._validate_vector(item.vector),
                        "created_at": now,
                    }
                    for item in batch
                ]
                stmt = pg_insert(ChunkEmbeddingRecord).values(rows)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["chunk_id", "indexing_generation"],
                    set_={
                        "embedding_model": stmt.excluded.embedding_model,
                        "embedding_version": stmt.excluded.embedding_version,
                        "embedding": stmt.excluded.embedding,
                        "page_number": stmt.excluded.page_number,
                        "chunk_index": stmt.excluded.chunk_index,
                        "created_at": stmt.excluded.created_at,
                    },
                )
                with self._session_factory() as db:
                    try:
                        db.execute(stmt)
                        db.commit()
                    except IntegrityError as fk_exc:
                        db.rollback()
                        # Parent document/session deleted mid-upsert: FK prevents orphan vectors.
                        if cancel_check is not None and cancel_check():
                            return upserted
                        raise DependencyUnavailableError(
                            "pgvector upsert interrupted by parent state change."
                        ) from fk_exc
                upserted += len(rows)
        except (ConfigurationError, DependencyUnavailableError):
            raise
        except Exception as exc:
            raise DependencyUnavailableError("pgvector upsert failed.") from exc
        return upserted

    def search(
        self,
        *,
        query_vector: Sequence[float],
        session_id: UUID,
        allowed_document_ids: Sequence[UUID],
        embedding_model: str | None = None,
        embedding_version: str | None = None,
        limit: int = 20,
        timeout_seconds: float | None = None,
    ) -> list[VectorSearchHit]:
        """Exact cosine similarity search scoped by session, docs, model, and active generation."""
        if not allowed_document_ids or limit <= 0:
            return []

        validated_query = self._validate_vector(query_vector)
        self.ensure_collection_ready()

        effective_timeout_ms = int(
            max(100, round((timeout_seconds or self.timeout_seconds) * 1000))
        )
        distance_expr = ChunkEmbeddingRecord.embedding.cosine_distance(validated_query)
        filters = [
            ChunkEmbeddingRecord.session_id == session_id,
            ChunkEmbeddingRecord.document_id.in_(list(allowed_document_ids)),
            DocumentRecord.id == ChunkEmbeddingRecord.document_id,
            DocumentRecord.session_id == session_id,
            DocumentRecord.status == "ready",
            DocumentRecord.indexing_generation == ChunkEmbeddingRecord.indexing_generation,
        ]
        if embedding_model is not None:
            filters.append(ChunkEmbeddingRecord.embedding_model == embedding_model)
        if embedding_version is not None:
            filters.append(ChunkEmbeddingRecord.embedding_version == embedding_version)

        stmt = (
            select(
                ChunkEmbeddingRecord.chunk_id,
                ChunkEmbeddingRecord.document_id,
                ChunkEmbeddingRecord.page_number,
                ChunkEmbeddingRecord.chunk_index,
                ChunkEmbeddingRecord.indexing_generation,
                distance_expr.label("cosine_distance"),
            )
            .where(*filters)
            .order_by(
                distance_expr.asc(),
                ChunkEmbeddingRecord.page_number.asc(),
                ChunkEmbeddingRecord.chunk_index.asc(),
                ChunkEmbeddingRecord.chunk_id.asc(),
            )
            .limit(limit)
        )

        try:
            with self._session_factory() as db:
                db.execute(text(f"SET LOCAL statement_timeout = {effective_timeout_ms}"))
                rows = db.execute(stmt).all()
        except ConfigurationError:
            raise
        except Exception as exc:
            raise DependencyUnavailableError("pgvector search request failed.") from exc

        hits = [
            VectorSearchHit(
                chunk_id=row.chunk_id,
                document_id=row.document_id,
                page_number=int(row.page_number),
                chunk_index=int(row.chunk_index),
                score=float(1.0 - float(row.cosine_distance)),
                indexing_generation=int(row.indexing_generation),
            )
            for row in rows
        ]
        hits.sort(key=lambda h: (-h.score, h.page_number, h.chunk_index, str(h.chunk_id)))
        return hits

    def delete_document_vectors(
        self,
        *,
        session_id: UUID,
        document_id: UUID,
        indexing_generation: int | None = None,
        collection_name: str | None = None,
    ) -> None:
        """Idempotently delete chunk vectors matching (session_id, document_id, optional gen)."""
        del collection_name
        stmt = delete(ChunkEmbeddingRecord).where(
            ChunkEmbeddingRecord.session_id == session_id,
            ChunkEmbeddingRecord.document_id == document_id,
        )
        if indexing_generation is not None:
            stmt = stmt.where(ChunkEmbeddingRecord.indexing_generation == indexing_generation)
        try:
            with self._session_factory() as db:
                db.execute(stmt)
                db.commit()
        except Exception as exc:
            raise DependencyUnavailableError("pgvector document deletion failed.") from exc

    def delete_session_vectors(
        self,
        *,
        session_id: UUID,
        collection_name: str | None = None,
    ) -> None:
        """Idempotently delete all chunk vectors belonging to session_id."""
        del collection_name
        stmt = delete(ChunkEmbeddingRecord).where(ChunkEmbeddingRecord.session_id == session_id)
        try:
            with self._session_factory() as db:
                db.execute(stmt)
                db.commit()
        except Exception as exc:
            raise DependencyUnavailableError("pgvector session deletion failed.") from exc

    def close(self) -> None:
        """Dispose owned engine if created specifically for this adapter."""
        if self._owns_engine:
            try:
                self._engine.dispose()
            except Exception:
                pass
