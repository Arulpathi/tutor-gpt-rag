"""Qdrant vector store abstraction with compatibility validation and payload filtering."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

if TYPE_CHECKING:
    from qdrant_client import QdrantClient
    from qdrant_client.models import Filter

from backend.app.core.config import Settings
from backend.app.core.errors import ConfigurationError, DependencyUnavailableError
from backend.app.storage.database import build_db_engine, build_session_factory


@dataclass(frozen=True, slots=True)
class VectorChunkPoint:
    """Minimal vector payload aligned with canonical PostgreSQL chunk IDs."""

    chunk_id: UUID
    document_id: UUID
    session_id: UUID
    page_number: int
    chunk_index: int
    vector: list[float]
    indexing_generation: int = 1


@dataclass(frozen=True, slots=True)
class VectorSearchHit:
    """Scored dense candidate returned by Qdrant before PostgreSQL revalidation."""

    chunk_id: UUID
    document_id: UUID
    page_number: int
    chunk_index: int
    score: float
    indexing_generation: int | None = None


def stable_point_id(chunk_id: UUID, *, indexing_generation: int = 1) -> str:
    """Derive deterministic generation-scoped UUID point ID from canonical chunk UUID."""
    return str(uuid5(NAMESPACE_URL, f"tutorgpt:chunk:{chunk_id}:gen:{indexing_generation}"))


@runtime_checkable
class VectorStore(Protocol):
    """Unified vector-storage interface shared by Qdrant and PostgreSQL pgvector adapters."""

    collection_name: str
    dimensions: int

    def ensure_collection_ready(self) -> None: ...

    def upsert_document_chunks(
        self,
        chunks: Sequence[VectorChunkPoint],
        *,
        embedding_model: str,
        embedding_version: str,
        batch_size: int = 16,
        cancel_check: Callable[[], bool] | None = None,
    ) -> int: ...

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
    ) -> list[VectorSearchHit]: ...

    def delete_document_vectors(
        self,
        *,
        session_id: UUID,
        document_id: UUID,
        indexing_generation: int | None = None,
        collection_name: str | None = None,
    ) -> None: ...

    def delete_session_vectors(
        self,
        *,
        session_id: UUID,
        collection_name: str | None = None,
    ) -> None: ...

    def close(self) -> None: ...


class QdrantVectorStore:
    """Qdrant vector store supporting remote HTTP and in-memory test backends."""

    def __init__(
        self,
        *,
        mode: str = "remote",
        url: str = "http://localhost:6333",
        api_key: str | None = None,
        collection_name: str = "tutorgpt_chunks",
        dimensions: int = 384,
        timeout_seconds: float = 5.0,
        client: QdrantClient | None = None,
    ) -> None:
        self.mode = mode
        self.url = url
        self.api_key = api_key
        self.collection_name = collection_name
        self.dimensions = dimensions
        self.timeout_seconds = timeout_seconds
        self._lock = threading.RLock()
        self._client = client
        self._collection_verified = False

    def _get_client(self) -> QdrantClient:
        if self._client is not None:
            return self._client
        with self._lock:
            if self._client is None:
                from qdrant_client import QdrantClient

                if self.mode == "memory":
                    self._client = QdrantClient(location=":memory:")
                else:
                    self._client = QdrantClient(
                        url=self.url,
                        api_key=self.api_key,
                        timeout=self.timeout_seconds,
                        check_compatibility=False,
                    )
            return self._client

    def ensure_collection_ready(self) -> None:
        """Create collection + payload indexes if missing, or validate compatibility."""
        if self._collection_verified:
            return
        with self._lock:
            if self._collection_verified:
                return
            from qdrant_client.models import Distance, PayloadSchemaType, VectorParams

            client = self._get_client()
            try:
                exists = client.collection_exists(self.collection_name)
                if not exists:
                    client.create_collection(
                        collection_name=self.collection_name,
                        vectors_config=VectorParams(
                            size=self.dimensions,
                            distance=Distance.COSINE,
                        ),
                    )
                    if self.mode != "memory":
                        client.create_payload_index(
                            collection_name=self.collection_name,
                            field_name="session_id",
                            field_schema=PayloadSchemaType.KEYWORD,
                        )
                        client.create_payload_index(
                            collection_name=self.collection_name,
                            field_name="document_id",
                            field_schema=PayloadSchemaType.KEYWORD,
                        )
                        client.create_payload_index(
                            collection_name=self.collection_name,
                            field_name="indexing_generation",
                            field_schema=PayloadSchemaType.INTEGER,
                        )
                        client.create_payload_index(
                            collection_name=self.collection_name,
                            field_name="embedding_model",
                            field_schema=PayloadSchemaType.KEYWORD,
                        )
                        client.create_payload_index(
                            collection_name=self.collection_name,
                            field_name="embedding_version",
                            field_schema=PayloadSchemaType.KEYWORD,
                        )
                else:
                    info = client.get_collection(self.collection_name)
                    vectors_cfg = info.config.params.vectors
                    if not isinstance(vectors_cfg, VectorParams):
                        raise ConfigurationError(
                            "Existing Qdrant collection vector configuration is incompatible."
                        )
                    if (
                        vectors_cfg.size != self.dimensions
                        or vectors_cfg.distance != Distance.COSINE
                    ):
                        raise ConfigurationError(
                            "Existing Qdrant collection dimensions or distance metric mismatch "
                            f"(expected size={self.dimensions}, cosine)."
                        )
                self._collection_verified = True
            except ConfigurationError:
                raise
            except Exception as exc:
                raise DependencyUnavailableError(
                    "Vector database collection verification failed."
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
        """Upsert normalized chunk vectors in batches with generation-scoped IDs and payload."""
        if not chunks:
            return 0
        if cancel_check is not None and cancel_check():
            return 0
        from qdrant_client.models import PointStruct

        self.ensure_collection_ready()
        client = self._get_client()

        upserted = 0
        try:
            for start in range(0, len(chunks), batch_size):
                if cancel_check is not None and cancel_check():
                    break
                batch = chunks[start : start + batch_size]
                points = [
                    PointStruct(
                        id=stable_point_id(
                            item.chunk_id,
                            indexing_generation=item.indexing_generation,
                        ),
                        vector=item.vector,
                        payload={
                            "session_id": str(item.session_id),
                            "document_id": str(item.document_id),
                            "chunk_id": str(item.chunk_id),
                            "indexing_generation": item.indexing_generation,
                            "page_number": item.page_number,
                            "chunk_index": item.chunk_index,
                            "embedding_model": embedding_model,
                            "embedding_version": embedding_version,
                        },
                    )
                    for item in batch
                ]
                client.upsert(
                    collection_name=self.collection_name,
                    points=points,
                    wait=True,
                )
                upserted += len(points)
        except ConfigurationError:
            raise
        except Exception as exc:
            raise DependencyUnavailableError("Vector database upsert failed.") from exc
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
        """Search Qdrant strictly scoped to session_id, allowed documents, and model version."""
        if not allowed_document_ids or limit <= 0:
            return []

        from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue

        self.ensure_collection_ready()
        client = self._get_client()

        must_conditions: list[FieldCondition] = [
            FieldCondition(key="session_id", match=MatchValue(value=str(session_id))),
            FieldCondition(
                key="document_id",
                match=MatchAny(any=[str(doc_id) for doc_id in allowed_document_ids]),
            ),
        ]
        if embedding_model is not None:
            must_conditions.append(
                FieldCondition(key="embedding_model", match=MatchValue(value=embedding_model))
            )
        if embedding_version is not None:
            must_conditions.append(
                FieldCondition(key="embedding_version", match=MatchValue(value=embedding_version))
            )

        query_filter = Filter(must=must_conditions)
        try:
            response = client.query_points(
                collection_name=self.collection_name,
                query=list(query_vector),
                query_filter=query_filter,
                limit=limit,
                with_payload=True,
                with_vectors=False,
                timeout=int(max(1, round(timeout_seconds or self.timeout_seconds))),
            )
        except ConfigurationError:
            raise
        except Exception as exc:
            raise DependencyUnavailableError("Vector search request failed.") from exc

        hits: list[VectorSearchHit] = []
        for point in response.points:
            payload = point.payload or {}
            try:
                raw_gen = payload.get("indexing_generation")
                hits.append(
                    VectorSearchHit(
                        chunk_id=UUID(str(payload["chunk_id"])),
                        document_id=UUID(str(payload["document_id"])),
                        page_number=int(payload["page_number"]),
                        chunk_index=int(payload["chunk_index"]),
                        score=float(point.score),
                        indexing_generation=int(raw_gen) if raw_gen is not None else None,
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue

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
        """Delete vectors matching (session_id, document_id) and optional generation."""
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        must_conditions: list[FieldCondition] = [
            FieldCondition(key="session_id", match=MatchValue(value=str(session_id))),
            FieldCondition(key="document_id", match=MatchValue(value=str(document_id))),
        ]
        if indexing_generation is not None:
            must_conditions.append(
                FieldCondition(
                    key="indexing_generation",
                    match=MatchValue(value=indexing_generation),
                )
            )
        self._delete_by_filter(
            Filter(must=must_conditions),
            collection_name=collection_name or self.collection_name,
        )

    def delete_session_vectors(
        self,
        *,
        session_id: UUID,
        collection_name: str | None = None,
    ) -> None:
        """Delete all vectors belonging to session_id."""
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        self._delete_by_filter(
            Filter(
                must=[FieldCondition(key="session_id", match=MatchValue(value=str(session_id)))]
            ),
            collection_name=collection_name or self.collection_name,
        )

    def _delete_by_filter(self, qdrant_filter: Filter, *, collection_name: str) -> None:
        from qdrant_client.models import FilterSelector

        client = self._get_client()
        try:
            if not client.collection_exists(collection_name):
                return
            client.delete(
                collection_name=collection_name,
                points_selector=FilterSelector(filter=qdrant_filter),
                wait=True,
            )
        except Exception as exc:
            raise DependencyUnavailableError("Vector deletion failed.") from exc

    def close(self) -> None:
        """Close underlying Qdrant client cleanly."""
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass


def build_vector_store(
    settings: Settings,
    *,
    db_engine: Engine | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> VectorStore:
    """Create configured VectorStore (qdrant or pgvector) without network sockets on import."""
    if settings.vector_store_provider == "pgvector":
        from backend.app.storage.pgvector_store import PgVectorStore

        owns_engine = db_engine is None
        engine = db_engine or build_db_engine(settings)
        factory = session_factory or build_session_factory(engine)
        return PgVectorStore(
            db_engine=engine,
            session_factory=factory,
            dimensions=settings.embedding_dimensions,
            timeout_seconds=settings.pgvector_timeout_seconds,
            owns_engine=owns_engine,
        )

    return QdrantVectorStore(
        mode=settings.qdrant_mode,
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None,
        collection_name=settings.qdrant_collection,
        dimensions=settings.embedding_dimensions,
        timeout_seconds=settings.qdrant_timeout_seconds,
    )
